"""Storage format for the on-disk HTTP response cache.

This module is the single home for everything the rest of the code knows
about how cache entries look on disk: the file naming, the compression,
the read/write/iterate/migrate operations. ``http_client.PoliteSession``
uses it to read and write entries, the ``cache`` CLI subcommands and the
diagnostics scripts use it to enumerate and rewrite them; nobody else
touches the file layout directly.

Entries are stored gzip-compressed as ``<key>.json.gz`` (R011: the v1
cache measured 243MB over 13,001 uncompressed files; a 600-file gzip
sample compressed 5.9x). The read path accepts both the compressed
format and the legacy plain ``<key>.json`` one (R012), so a pre-migration
cache replays with zero re-fetch from odessa3.org, and
``migrate`` converts a plain cache in place, crash-safely: the
compressed copy is written atomically *before* the plain file is
unlinked, so a crash mid-migration can never lose an entry -- the worst
case is a key with both files present, and the gz-first read order plus
a re-run of ``migrate`` heals that.

The key is the v1 cache key, moved here VERBATIM from
``PoliteSession._cache_key`` (sha256 of the sorted-JSON request payload).
Keys must stay byte-identical to v1 -- the real cache's 13,001 filenames
depend on it; ``tests/test_cache_store.py`` pins the formula with
committed golden digests.

This module is IO-only by contract: no HTTP imports, no session
construction, no network. ``cache_dir=None`` is inert (read returns
None, write is a no-op, iteration is empty) so callers that run with the
cache disabled can pass their config straight through.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import zlib
from collections.abc import Iterator
from pathlib import Path

PLAIN_SUFFIX = ".json"
GZ_SUFFIX = ".json.gz"
#: Scratch name used by the atomic write below; never a valid entry name
#: (it ends in ``.tmp``, which neither entry suffix matches).
TMP_SUFFIX = GZ_SUFFIX + ".tmp"


def _ensure_cache_dir(path: Path) -> None:
    """Create ``path`` as a directory, healing a broken symlink at that path.

    ``Path.mkdir(exist_ok=True)`` only suppresses the error when the
    existing entry *is* a directory.  A dangling or circular symlink
    (which ``is_dir()`` returns False for) still raises
    ``FileExistsError``.  A broken symlink carries no data, so we
    remove it and retry.  A non-symlink non-directory (regular file)
    is a real conflict -- we raise with a clear message.
    """
    try:
        path.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        if path.is_symlink():
            path.unlink()
            path.mkdir(parents=True, exist_ok=True)
        else:
            raise FileExistsError(
                f"cache path exists but is not a directory: {path}"
            ) from None


def cache_key(method: str, url: str, params: dict | None = None, data: dict | None = None) -> str:
    """The v1 cache key: sha256 of the sorted-JSON request identity.

    Moved verbatim from ``PoliteSession._cache_key``. The ``or {}``
    normalisation (None -> empty dict) is part of the formula -- changing
    it changes every filename. ``default=str`` is inert for the str/dict
    payloads the pipeline passes but kept for byte-identity with v1.
    """
    payload = json.dumps(
        {"method": method, "url": url, "params": params or {}, "data": data or {}},
        sort_keys=True, default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def entry_paths(cache_dir: Path | str, key: str) -> tuple[Path, Path]:
    """The (gz_path, plain_path) pair an entry lives at in ``cache_dir``.

    ``key`` is always a hex digest produced by ``cache_key``, so no path
    sanitisation is needed or wanted.
    """
    base = Path(cache_dir)
    return base / f"{key}{GZ_SUFFIX}", base / f"{key}{PLAIN_SUFFIX}"


def _decode_gz(raw: bytes) -> dict:
    """Parse one compressed entry body, raising on any corruption."""
    return json.loads(gzip.decompress(raw).decode("utf-8"))


def read_entry(cache_dir: Path | str | None, key: str) -> dict | None:
    """Read one entry, compressed copy first, plain fallback second.

    The gz-first order makes the compressed copy authoritative after a
    write or migration; the plain fallback is what makes a crash
    mid-migration self-healing (R012). Returns None when neither file
    parses -- a corrupt or missing entry is a cache miss, never an
    error, so a bad file can never crash a crawl.
    """
    if cache_dir is None:
        return None
    gz_path, plain_path = entry_paths(cache_dir, key)
    # gzip corruption surfaces as BadGzipFile (OSError), EOFError
    # (truncated stream) or zlib.error (bad deflate data); JSON
    # corruption as ValueError. All mean "treat this copy as absent".
    for path, decode in ((gz_path, _decode_gz), (plain_path, _read_plain)):
        try:
            return decode(path.read_bytes())
        except (OSError, EOFError, ValueError, zlib.error):
            continue
    return None


def _read_plain(raw: bytes) -> dict:
    return json.loads(raw.decode("utf-8"))


def write_entry(cache_dir: Path | str | None, key: str, data: dict) -> None:
    """Write one entry as an atomically-replaced ``<key>.json.gz`` file.

    The payload is gzip-compressed UTF-8 JSON with ``mtime=0``, making
    writes byte-deterministic (two writes of the same entry are
    byte-identical). The compressed bytes land at a ``.tmp`` name first
    and are ``os.replace``d into place -- a crash can never truncate an
    entry. A stale plain ``<key>.json`` sibling is unlinked afterwards,
    so a rewritten (e.g. ``--refresh-cache``) or migrated entry never
    leaves a shadowing older copy behind.
    """
    if cache_dir is None:
        return
    gz_path, plain_path = entry_paths(cache_dir, key)
    _ensure_cache_dir(gz_path.parent)
    payload = gzip.compress(
        json.dumps(data, sort_keys=True).encode("utf-8"), compresslevel=9, mtime=0
    )
    tmp_path = gz_path.with_name(gz_path.name + ".tmp")
    tmp_path.write_bytes(payload)
    os.replace(tmp_path, gz_path)
    if plain_path.exists():
        plain_path.unlink()


def iter_entries(cache_dir: Path | str | None) -> Iterator[tuple[Path, dict | None]]:
    """Yield ``(path, entry_or_None)`` for every entry file in ``cache_dir``.

    Explicit ``endswith`` checks select the entry names: ``.json.gz``
    does not match ``.json`` (and vice versa), and ``.json.gz.tmp``
    scratch files match neither. Unreadable files are yielded with None
    so a corrupt entry degrades one entry, not the whole scan.
    """
    if cache_dir is None:
        return
    base = Path(cache_dir)
    if not base.is_dir():
        return
    for path in sorted(base.iterdir()):
        if not path.is_file():
            continue
        if path.name.endswith(GZ_SUFFIX):
            decode = _decode_gz
        elif path.name.endswith(PLAIN_SUFFIX):
            decode = _read_plain
        else:
            continue
        try:
            yield path, decode(path.read_bytes())
        except (OSError, EOFError, ValueError, zlib.error):
            yield path, None


def migrate(cache_dir: Path | str) -> dict:
    """Convert a plain v1 cache to compressed entries in place.

    For each plain entry: parse it (on failure leave the file untouched
    and count it under ``"corrupt"``), write the compressed copy through
    the same atomic path ``write_entry`` uses (which also unlinks the
    plain file), and count it under ``"compressed"``. Compressed entries
    already present count under ``"already_gz"``, stale ``*.json.gz.tmp``
    scratch files are removed (``"tmp_removed"``), and
    ``"bytes_before"``/``"bytes_after"`` report the on-disk entry size
    across the whole directory.

    A missing (or None) ``cache_dir`` raises ``FileNotFoundError`` --
    callers turn that into a usage error. The migration is idempotent:
    a second run converts nothing. It never constructs a session and
    never touches the network.
    """
    if cache_dir is None:
        raise FileNotFoundError("no cache directory configured")
    base = Path(cache_dir)
    if not base.is_dir():
        raise FileNotFoundError(f"cache directory does not exist: {base}")

    def _entry_files() -> list[Path]:
        return [
            p for p in base.iterdir()
            if p.is_file() and (p.name.endswith(GZ_SUFFIX) or p.name.endswith(PLAIN_SUFFIX))
        ]

    counts = {
        "compressed": 0, "corrupt": 0, "already_gz": 0, "tmp_removed": 0,
        "bytes_before": 0, "bytes_after": 0,
    }
    entry_files = _entry_files()
    counts["bytes_before"] = sum(p.stat().st_size for p in entry_files)

    for path in sorted(base.iterdir()):
        if path.is_file() and path.name.endswith(TMP_SUFFIX):
            path.unlink()
            counts["tmp_removed"] += 1

    for path in entry_files:
        if path.name.endswith(GZ_SUFFIX):
            counts["already_gz"] += 1
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            counts["corrupt"] += 1
            continue
        # write_entry writes the compressed copy atomically and unlinks
        # this plain file afterwards; a crash between the two leaves both
        # files, which read_entry resolves gz-first and a re-run heals.
        write_entry(base, path.name[: -len(PLAIN_SUFFIX)], data)
        counts["compressed"] += 1

    counts["bytes_after"] = sum(p.stat().st_size for p in _entry_files())
    return counts