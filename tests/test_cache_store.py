"""Tests for ``odessa_tool.cache_store`` -- the single home for the
on-disk cache format.

The load-bearing tests here are the golden key digests: the real cache
holds 13,001 files named by the v1 key formula, so any drift in
``cache_key`` silently orphans the whole cache. The digests are
committed literals computed against the v1 formula (the one that lived
in ``PoliteSession._cache_key`` before the storage layer existed), not
derived from the implementation under test.

Everything else pins the storage contract: dual-format reads (gz first,
plain fallback -- R012), atomic deterministic writes (R011), and an
in-place, idempotent, offline ``migrate``.
"""

import gzip
import json

import pytest

from odessa_tool import cache_store


# Golden key-compatibility digests, computed against the v1 formula and
# committed as literals: sha256 of json.dumps(
#   {"method", "url", "params": params or {}, "data": data or {}},
#   sort_keys=True, default=str).encode("utf-8").
# "Stumpp Karl" is the project's standing long-dead public test subject.
GOLDEN_KEYS = [
    (("GET", "https://example.invalid/x", None, None),
     "8f0da91a1b7f29bc0c3e9de246557e09c918936e251ae15f198f8c4784b7b6f1"),
    (("POST", "https://odessa3.org/cgi-bin/search.exe", None,
      {"query": "Stumpp Karl", "db": "1"}),
     "d6c7fc6fe0e9dca4da4e5d1b8eb614c617f15676e9f827f7d5e46b07dfa2adf1"),
    (("GET", "https://odessa3.org/search.html", None, None),
     "f0dabc30736a6baf32f74f2e8b9dc2457773d1aa63fe5fffcf85a5bb74bfec47"),
]


@pytest.mark.parametrize("args,expected", GOLDEN_KEYS)
def test_cache_key_matches_the_v1_formula_byte_for_byte(args, expected):
    """A key drift renames every future write and orphans the real
    13,001-file cache; these committed digests are the tripwire."""
    assert cache_store.cache_key(*args) == expected


def test_cache_key_none_and_empty_payloads_hash_identically():
    """The ``or {}`` normalisation is part of the v1 formula: passing
    None and passing {} must produce the same key."""
    assert cache_store.cache_key("GET", "https://example.invalid/x") == \
        cache_store.cache_key("GET", "https://example.invalid/x", {}, {})


def test_write_and_read_roundtrip_preserves_the_dict(tmp_path):
    data = {
        "status_code": 200,
        "url": "https://odessa3.org/some/doc.html",
        "text": "<html>synthetic family group sheet</html>",
        "headers": {"Content-Type": "text/html"},
        "request": {"method": "GET", "url": "https://odessa3.org/some/doc.html"},
    }
    key = cache_store.cache_key("GET", data["url"])
    cache_store.write_entry(tmp_path, key, data)
    assert cache_store.read_entry(tmp_path, key) == data


def test_plain_v1_shaped_entry_reads_back(tmp_path):
    """A hand-written legacy entry (only the v1 fields, no request
    record) must read back exactly as the old read path served it."""
    data = {"status_code": 200, "url": "https://odessa3.org/x.html",
            "text": "synthetic", "headers": {"Content-Type": "text/html"}}
    key = cache_store.cache_key("GET", data["url"])
    (tmp_path / f"{key}.json").write_text(json.dumps(data), encoding="utf-8")
    assert cache_store.read_entry(tmp_path, key) == data


def test_gz_copy_is_preferred_when_both_exist(tmp_path):
    """gz-first: after a write or migration the compressed copy is
    authoritative, even when a stale plain sibling survives."""
    data = {"status_code": 200, "url": "https://odessa3.org/x.html", "text": "compressed"}
    stale = {"status_code": 200, "url": "https://odessa3.org/x.html", "text": "stale-plain"}
    key = cache_store.cache_key("GET", data["url"])
    (tmp_path / f"{key}.json").write_text(json.dumps(stale), encoding="utf-8")
    cache_store.write_entry(tmp_path, key, data)
    assert cache_store.read_entry(tmp_path, key) == data


def test_corrupt_gz_falls_back_to_the_plain_entry(tmp_path):
    """A truncated/garbage gz file must not mask a readable plain
    sibling -- the crash-mid-migration self-healing path."""
    data = {"status_code": 200, "url": "https://odessa3.org/x.html", "text": "plain"}
    key = cache_store.cache_key("GET", data["url"])
    (tmp_path / f"{key}.json.gz").write_bytes(b"\x1f\x8b garbage not gzip")
    (tmp_path / f"{key}.json").write_text(json.dumps(data), encoding="utf-8")
    assert cache_store.read_entry(tmp_path, key) == data


def test_unreadable_entries_read_as_none(tmp_path):
    """Corrupt gz, corrupt plain and a missing key are cache misses
    (None), never errors -- a bad file can never crash a crawl."""
    key = cache_store.cache_key("GET", "https://odessa3.org/x.html")
    (tmp_path / f"{key}.json.gz").write_bytes(b"not gzip at all")
    (tmp_path / f"{key}.json").write_text("{not json", encoding="utf-8")
    assert cache_store.read_entry(tmp_path, key) is None
    assert cache_store.read_entry(tmp_path, cache_store.cache_key("GET", "missing")) is None


def test_read_entry_with_no_cache_dir_is_inert():
    assert cache_store.read_entry(None, "anykey") is None


def test_write_removes_the_stale_plain_sibling(tmp_path):
    """A rewritten entry must never leave an older plain copy shadowed
    behind the new compressed one."""
    key = cache_store.cache_key("GET", "https://odessa3.org/x.html")
    plain = tmp_path / f"{key}.json"
    plain.write_text(json.dumps({"status_code": 200, "url": "x", "text": "old"}),
                     encoding="utf-8")
    cache_store.write_entry(tmp_path, key, {"status_code": 200, "url": "x", "text": "new"})
    assert not plain.exists()
    assert cache_store.read_entry(tmp_path, key)["text"] == "new"


def test_write_is_byte_deterministic_and_smaller_than_plain_json(tmp_path):
    """mtime=0 makes two writes of the same entry byte-identical, and
    compression makes repetitive synthetic text strictly smaller than
    the uncompressed v1 layout."""
    text = ("husband:   Example          Sterbweiderich          1 Jan 1901 Someplace\n" * 40)
    data = {"status_code": 200, "url": "https://odessa3.org/x.html", "text": text,
            "headers": {"Content-Type": "text/plain"}}
    key = cache_store.cache_key("GET", data["url"])
    cache_store.write_entry(tmp_path, key, data)
    first = (tmp_path / f"{key}.json.gz").read_bytes()
    cache_store.write_entry(tmp_path, key, data)
    second = (tmp_path / f"{key}.json.gz").read_bytes()
    assert first == second
    plain_size = len(json.dumps(data).encode("utf-8"))
    assert len(first) < plain_size
    assert gzip.decompress(first) == json.dumps(data, sort_keys=True).encode("utf-8")


def test_write_with_no_cache_dir_is_inert():
    cache_store.write_entry(None, "anykey", {"status_code": 200})  # must not raise


def test_entry_paths_returns_gz_then_plain(tmp_path):
    gz_path, plain_path = cache_store.entry_paths(tmp_path, "abc123")
    assert gz_path == tmp_path / "abc123.json.gz"
    assert plain_path == tmp_path / "abc123.json"


def test_iter_entries_yields_both_formats_and_none_for_unreadable(tmp_path):
    gz_data = {"status_code": 200, "url": "https://odessa3.org/gz.html", "text": "gz"}
    plain_data = {"status_code": 200, "url": "https://odessa3.org/plain.html", "text": "plain"}
    gz_key = cache_store.cache_key("GET", gz_data["url"])
    plain_key = cache_store.cache_key("GET", plain_data["url"])
    cache_store.write_entry(tmp_path, gz_key, gz_data)
    (tmp_path / f"{plain_key}.json").write_text(json.dumps(plain_data), encoding="utf-8")
    corrupt_key = cache_store.cache_key("GET", "https://odessa3.org/corrupt.html")
    (tmp_path / f"{corrupt_key}.json").write_text("{{{", encoding="utf-8")
    # A scratch file and an unrelated file match neither entry suffix.
    (tmp_path / f"{gz_key}.json.gz.tmp").write_bytes(b"partial write")
    (tmp_path / "unrelated.txt").write_text("nope", encoding="utf-8")

    entries = dict(cache_store.iter_entries(tmp_path))
    assert len(entries) == 3
    by_name = {p.name: e for p, e in entries.items()}
    assert by_name[f"{gz_key}.json.gz"] == gz_data
    assert by_name[f"{plain_key}.json"] == plain_data
    assert by_name[f"{corrupt_key}.json"] is None


def test_iter_entries_with_no_or_missing_dir_yields_nothing(tmp_path):
    assert list(cache_store.iter_entries(None)) == []
    assert list(cache_store.iter_entries(tmp_path / "absent")) == []


def _write_plain_entry(base, url, text):
    key = cache_store.cache_key("GET", url)
    (base / f"{key}.json").write_text(
        json.dumps({"status_code": 200, "url": url, "text": text,
                    "headers": {"Content-Type": "text/html"}}),
        encoding="utf-8")
    return key


def test_migrate_compresses_unlinks_counts_and_reports_bytes(tmp_path):
    keys = [
        _write_plain_entry(tmp_path, f"https://odessa3.org/doc{i}.html",
                           "synthetic family sheet\n" * 10)
        for i in range(3)
    ]
    counts = cache_store.migrate(tmp_path)

    assert counts["compressed"] == 3
    assert counts["corrupt"] == 0
    for key in keys:
        assert not (tmp_path / f"{key}.json").exists()
        assert (tmp_path / f"{key}.json.gz").exists()
        assert cache_store.read_entry(tmp_path, key)["text"].startswith("synthetic")
    assert counts["bytes_before"] > counts["bytes_after"] > 0


def test_migrate_is_idempotent(tmp_path):
    _write_plain_entry(tmp_path, "https://odessa3.org/one.html", "one\n" * 20)
    _write_plain_entry(tmp_path, "https://odessa3.org/two.html", "two\n" * 20)
    first = cache_store.migrate(tmp_path)
    second = cache_store.migrate(tmp_path)

    assert first["compressed"] == 2
    assert second["compressed"] == 0
    assert second["already_gz"] == 2
    assert second["corrupt"] == 0
    assert second["bytes_before"] == second["bytes_after"]


def test_migrate_leaves_a_corrupt_plain_file_untouched_and_counts_it(tmp_path):
    good_key = _write_plain_entry(tmp_path, "https://odessa3.org/good.html", "good\n" * 5)
    corrupt = tmp_path / f"{cache_store.cache_key('GET', 'https://odessa3.org/bad.html')}.json"
    corrupt.write_text("{ broken", encoding="utf-8")
    before = corrupt.read_bytes()

    counts = cache_store.migrate(tmp_path)

    assert counts["corrupt"] == 1
    assert counts["compressed"] == 1
    assert corrupt.exists() and corrupt.read_bytes() == before
    assert not (tmp_path / f"{good_key}.json").exists()


def test_migrate_counts_gz_only_files_and_removes_stale_tmp(tmp_path):
    gz_key = cache_store.cache_key("GET", "https://odessa3.org/already.html")
    cache_store.write_entry(tmp_path, gz_key, {"status_code": 200, "url": "x", "text": "gz"})
    tmp_file = tmp_path / f"{gz_key}.json.gz.tmp"
    tmp_file.write_bytes(b"stale scratch")

    counts = cache_store.migrate(tmp_path)

    assert counts["already_gz"] == 1
    assert counts["tmp_removed"] == 1
    assert not tmp_file.exists()
    assert cache_store.read_entry(tmp_path, gz_key) is not None


def test_write_heals_a_broken_symlink_at_the_cache_dir_path(tmp_path):
    """A dangling or circular symlink at the cache-dir path is removed
    and replaced with a real directory -- the symlink carries no data."""
    cache_dir = tmp_path / "cache"
    cache_dir.symlink_to(cache_dir)  # circular symlink
    data = {"status_code": 200, "url": "https://odessa3.org/x.html", "text": "ok"}
    key = cache_store.cache_key("GET", data["url"])
    cache_store.write_entry(cache_dir, key, data)
    assert cache_dir.is_dir()
    assert cache_store.read_entry(cache_dir, key) == data


def test_write_raises_when_cache_dir_is_a_regular_file(tmp_path):
    """A regular file at the cache-dir path is a real conflict -- we
    raise with a clear message, not a confusing pathlib traceback."""
    cache_dir = tmp_path / "cache"
    cache_dir.write_text("I am a file", encoding="utf-8")
    data = {"status_code": 200, "url": "https://odessa3.org/x.html", "text": "ok"}
    key = cache_store.cache_key("GET", data["url"])
    with pytest.raises(FileExistsError, match="not a directory"):
        cache_store.write_entry(cache_dir, key, data)


def test_migrate_on_a_missing_dir_raises_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        cache_store.migrate(tmp_path / "absent")
    with pytest.raises(FileNotFoundError):
        cache_store.migrate(None)