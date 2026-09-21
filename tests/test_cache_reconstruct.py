"""Reconstruct guards: ``odessa-tool cache reconstruct`` bootstraps
request records for pre-audit entries fully offline (R013, R014).

The v1 cache key is sha256 of the sorted-JSON request payload, so a
derived key matching a filename is cryptographic proof that payload
produced the entry (a collision aside). Reconstruction front-runs the
per-query brute force docs/open_tasks.md section 8 once had to do by
hand: it derives the exact search payload keys for the names file x the
cached form's categories x both name orders, and writes honest, marked
``"reconstructed": true`` records into the matching entries that lack
one -- never overwriting a real record, never fetching, never inventing
a fetch time (no ``at`` field).

The synthetic mini-cache is built in tmp_path from the committed
fixtures (search page, results page, and the redirect-shaped document
entry whose file key is the scheme-swapped http URL of the hit while the
stored url is the https final URL). Every test in this module runs under
the same class-level transport stub discipline as the INV-04 guards
(tests/test_invariants.py, D-13) -- except here the stub *raises* on any
``requests.Session`` use, so a single network attempt fails the test:
the whole flow is proven offline by construction.

Names are drawn from the committed synthetic lexicon
(``SYNTHETIC_POOL`` in scripts/scan_personal_data.py) and asserted never
to reach stdout/stderr (INV-05: reconstruct reports counts only).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import requests

from odessa_tool import cache_store, cli
from odessa_tool.config import ODESSA_BASE_URL, ODESSA_SEARCH_PAGE
from odessa_tool.site import parse_search_form

from .conftest import load_fixture

# A fully synthetic name pair (SYNTHETIC_POOL): jakob (given) + rehberg
# (surname). The searched name only flows into the reconstructed
# records; the committed results fixture's own text names the standing
# long-dead public subject, which parse_results does not need to match.
_GIVEN, _SURNAME = "Jakob", "Rehberg"
_NAME = f"{_GIVEN} {_SURNAME}"
_NAME_NEVER_SEARCHED = "Anna Kessler"

# The document URL the committed search-results fixture links (the first
# <dt> hit), absolutized the way parsing._absolutize does.
_DOC_URL_FINAL = ODESSA_BASE_URL + "/collections/families/stumpp_family.txt"

# A minimal synthetic family-group sheet for the document entry's body
# (the INV-01/02/03 row shape; Karl Stumpp is the standing test subject,
# spouse and child invented).
_DOC_TEXT = (
    "husband:   Stumpp          Karl              15 Jan 1896 Alexanderhilf\n"
    "wife:      Braun           Sophie             3 Mar 1899 Arzis\n"
    "children:                  Sterbweiderich          9 Jul 1922 Arzis\n"
)

# An inline synthetic search page with a POST form (the real site's
# shape per docs/open_tasks.md section 8 and the T01 golden digests),
# exercising the POST branch of the payload-key derivation.
_POST_FORM_HTML = (
    "<html><body><form action=\"/cgi-bin/search.exe\" method=\"post\">"
    "<input type=\"text\" name=\"query\" />"
    "<select name=\"db\"><option value=\"1\">Bessarabian Collection</option></select>"
    "</form></body></html>"
)

# The document entry's file key: the scheme-swapped http URL of the hit
# (the site links http://, the key was computed on that), while the
# entry body stores the https final URL (requests followed the
# redirect).
_DOC_KEY_URL = "http://" + _DOC_URL_FINAL[len("https://"):]


@pytest.fixture(autouse=True)
def forbid_transport(monkeypatch):
    """Raise on ANY requests.Session use: reconstruction is offline by
    construction, and one network attempt must fail the test loudly."""
    def _raise(*_args, **_kwargs):
        raise AssertionError("cache reconstruct must never touch the network")

    monkeypatch.setattr(requests.Session, "get", _raise)
    monkeypatch.setattr(requests.Session, "post", _raise)
    monkeypatch.setattr(requests.Session, "request", _raise)


def _form() -> dict:
    """The committed form fixture, parsed exactly the way reconstruct
    parses the cached search page -- so the test's keys are computed
    from the same form fields the command derives, not a hardcoded
    guess."""
    return parse_search_form(load_fixture("search_form_page.html"))


def _search_key(name: str, form: dict, category_display: str,
                method: str | None = None) -> str:
    """The exact cache key ``PoliteSession`` computes for one search of
    ``name`` in ``category_display``, per the form's method and fields."""
    method = method or form["method"]
    payload = {
        form["query_field_name"]: name,
        form["category_field_name"]: form["category_map"][category_display],
    }
    if method == "post":
        return cache_store.cache_key("POST", form["action_url"], None, payload)
    return cache_store.cache_key("GET", form["action_url"], payload, None)


def _write_entry(cache_dir: Path, key: str, url: str, text: str,
                 content_type: str = "text/html", request: dict | None = None) -> None:
    entry = {
        "status_code": 200,
        "url": url,
        "text": text,
        "headers": {"Content-Type": content_type},
    }
    if request is not None:
        entry["request"] = request
    cache_store.write_entry(cache_dir, key, entry)


def _build_cache(cache_dir: Path, *, with_page: bool = True,
                 page_html: str | None = None,
                 searched_name: str = _NAME,
                 search_request: dict | None = None) -> None:
    """A synthetic mini-cache with the three shapes reconstruction must
    recognise: the search page (pre-audit), one search entry keyed
    exactly as the pipeline computes it (pre-audit unless
    ``search_request`` is given), and one document entry under the
    scheme-swapped http key of the hit while its stored url is the https
    final URL (the redirect shape). With ``page_html`` set, only the
    page is written -- for tests that seed their own search entries
    against a non-fixture form."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    if with_page:
        _write_entry(
            cache_dir,
            cache_store.cache_key("GET", ODESSA_SEARCH_PAGE),
            ODESSA_SEARCH_PAGE,
            page_html if page_html is not None else load_fixture("search_form_page.html"),
        )
    if page_html is not None:
        return
    form = _form()
    _write_entry(
        cache_dir,
        _search_key(searched_name, form, "Bessarabian Collection"),
        form["action_url"],
        load_fixture("search_results_dt.html"),
        request=search_request,
    )
    _write_entry(
        cache_dir,
        cache_store.cache_key("GET", _DOC_KEY_URL),
        _DOC_URL_FINAL,
        _DOC_TEXT,
        content_type="text/plain",
    )


def _names_file(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "names.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _run(capsys, cache_dir: Path, names_file: Path) -> tuple[int, str, str]:
    """Drive the real dispatch path (cli.main) and return (code, out, err)."""
    code = cli.main([
        "cache", "reconstruct",
        "--cache-dir", str(cache_dir),
        "--names-file", str(names_file),
    ])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _counts(out: str) -> dict:
    for line in out.splitlines():
        if line.startswith("reconstruct counts: "):
            return ast.literal_eval(line[len("reconstruct counts: "):])
    raise AssertionError(f"no reconstruct counts line in output:\n{out}")


def test_bootstraps_search_document_and_page_records(tmp_path, capsys):
    """The full bootstrap over a pre-audit mini-cache: the search entry
    gains a reconstructed record naming the searched name and category
    (and no fabricated ``at``), the redirect-shaped document entry gains
    the hit's name/category while keeping its https stored url, and the
    search-page entry gains its honestly empty-context record."""
    cache_dir = tmp_path / "cache"
    _build_cache(cache_dir)
    names_file = _names_file(tmp_path, ["# researcher names, never commit", "", _NAME])

    code, out, err = _run(capsys, cache_dir, names_file)

    assert code == 0, err
    form = _form()
    counts = _counts(out)
    # 1 name x 3 fixture categories x 2 name orders = 6 candidate keys.
    assert counts["keys_tried"] == 6
    assert counts["matches"] == 1
    assert counts["searches_reconstructed"] == 1
    assert counts["documents_reconstructed"] == 1
    assert counts["search_page_reconstructed"] == 1
    assert counts["skipped_already_recorded"] == 0

    search = cache_store.read_entry(
        cache_dir, _search_key(_NAME, form, "Bessarabian Collection"))
    assert search["request"] == {
        "method": "GET",
        "url": form["action_url"],
        "params": {"query": _NAME, "db": form["category_map"]["Bessarabian Collection"]},
        "data": None,
        "search_name": _NAME,
        "search_category": "Bessarabian Collection",
        "reconstructed": True,
    }, "no 'at' field: the fetch time is unknown and must not be fabricated"

    doc = cache_store.read_entry(cache_dir, cache_store.cache_key("GET", _DOC_KEY_URL))
    assert doc["request"]["url"] == _DOC_URL_FINAL, (
        "the record's url stays the entry's own stored (final) https URL"
    )
    assert doc["request"]["search_name"] == _NAME
    assert doc["request"]["search_category"] == "Bessarabian Collection"
    assert doc["request"]["reconstructed"] is True
    assert doc["url"] == _DOC_URL_FINAL  # entry body untouched

    page = cache_store.read_entry(cache_dir, cache_store.cache_key("GET", ODESSA_SEARCH_PAGE))
    assert page["request"] == {
        "method": "GET",
        "url": ODESSA_SEARCH_PAGE,
        "params": None,
        "data": None,
        "search_name": "",
        "search_category": "",
        "reconstructed": True,
    }

    # INV-05: counts only -- the searched name never reaches the console.
    assert _NAME not in out
    assert _NAME not in err


def test_already_recorded_entry_is_left_byte_identical(tmp_path, capsys):
    """An entry already carrying a request record is never touched -- not
    rewritten, not re-gzipped, byte-identical on disk. Its document is
    deliberately left pre-audit too: only *reconstructed* search entries
    feed the document pass (a recorded entry's docs were recorded when
    it was written)."""
    cache_dir = tmp_path / "cache"
    form = _form()
    search_key = _search_key(_NAME, form, "Bessarabian Collection")
    real_record = {
        "method": "GET", "url": form["action_url"],
        "params": {"query": _NAME, "db": form["category_map"]["Bessarabian Collection"]},
        "data": None, "search_name": _NAME, "search_category": "Bessarabian Collection",
        "at": "2026-01-01T00:00:00+00:00",
    }
    _build_cache(cache_dir, search_request=real_record)
    gz_path, plain_path = cache_store.entry_paths(cache_dir, search_key)
    record_file = gz_path if gz_path.exists() else plain_path
    before = record_file.read_bytes()

    code, out, err = _run(capsys, cache_dir, _names_file(tmp_path, [_NAME]))

    assert code == 0, err
    counts = _counts(out)
    assert counts["matches"] == 1
    assert counts["searches_reconstructed"] == 0
    assert counts["skipped_already_recorded"] == 1
    assert record_file.read_bytes() == before, (
        "the entry already carrying a record must be byte-identical"
    )
    entry = cache_store.read_entry(cache_dir, search_key)
    assert entry["request"] == real_record
    doc = cache_store.read_entry(cache_dir, cache_store.cache_key("GET", _DOC_KEY_URL))
    assert doc is not None and "request" not in doc


def test_missing_search_page_exits_1(tmp_path, capsys):
    """Without the cached search page reconstruction cannot discover the
    form offline; it exits 1 and never fetches (the transport stub would
    raise)."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    code, _out, err = _run(capsys, cache_dir, _names_file(tmp_path, [_NAME]))
    assert code == 1
    assert "search page not in cache" in err


def test_malformed_names_line_exits_2_with_file_line(tmp_path, capsys):
    """A line with fewer than two words is a loud error naming file and
    line -- and, unlike compare_extraction's loader, it withholds the
    line text: it may be a real name fragment (INV-05)."""
    cache_dir = tmp_path / "cache"
    _build_cache(cache_dir)
    names_file = _names_file(tmp_path, ["# comment", "", "OnlyOneWord"])
    code, _out, err = _run(capsys, cache_dir, names_file)
    assert code == 2
    assert f"{names_file}:3" in err
    assert "OnlyOneWord" not in err


def test_never_searched_names_exit_0_with_honest_zeros(tmp_path, capsys):
    """Zero matches is a valid outcome: exit 0, zero search/document
    reconstructions. The search-page record is still bootstrapped -- its
    key derives from a constant URL, provable with no names at all."""
    cache_dir = tmp_path / "cache"
    _build_cache(cache_dir)
    code, out, err = _run(
        capsys, cache_dir, _names_file(tmp_path, [_NAME_NEVER_SEARCHED]))
    assert code == 0, err
    counts = _counts(out)
    assert counts["keys_tried"] == 6
    assert counts["matches"] == 0
    assert counts["searches_reconstructed"] == 0
    assert counts["documents_reconstructed"] == 0
    assert counts["search_page_reconstructed"] == 1
    assert _NAME_NEVER_SEARCHED not in out and _NAME_NEVER_SEARCHED not in err


def test_reconstruct_is_idempotent(tmp_path, capsys):
    """A second run rewrites nothing: the entries reconstructed by the
    first run now carry records and are skipped; every cache file is
    byte-identical across the second run."""
    cache_dir = tmp_path / "cache"
    _build_cache(cache_dir)
    names_file = _names_file(tmp_path, [_NAME])
    code_first, out_first, err = _run(capsys, cache_dir, names_file)
    assert code_first == 0, err
    assert _counts(out_first)["searches_reconstructed"] == 1

    def snapshot() -> dict[str, bytes]:
        return {p.name: p.read_bytes() for p in sorted(cache_dir.iterdir()) if p.is_file()}

    before = snapshot()
    code_second, out_second, err = _run(capsys, cache_dir, names_file)
    assert code_second == 0, err
    counts = _counts(out_second)
    assert counts["searches_reconstructed"] == 0
    assert counts["documents_reconstructed"] == 0
    assert counts["skipped_already_recorded"] == 2  # the search entry + the page
    assert snapshot() == before, "the second run must not rewrite a single byte"


def test_post_form_branch_writes_a_post_record(tmp_path, capsys):
    """With a POST form cached (the real site's shape), the derived key
    is the POST payload key and the reconstructed record carries the
    posted data with params None."""
    cache_dir = tmp_path / "cache"
    _build_cache(cache_dir, page_html=_POST_FORM_HTML)
    post_form = {
        "action_url": ODESSA_BASE_URL + "/cgi-bin/search.exe",
        "method": "post",
        "query_field_name": "query",
        "category_field_name": "db",
        "category_map": {"Bessarabian Collection": "1"},
    }
    _write_entry(
        cache_dir,
        _search_key(_NAME, post_form, "Bessarabian Collection", method="post"),
        post_form["action_url"],
        load_fixture("search_results_dt.html"),
    )

    code, out, err = _run(capsys, cache_dir, _names_file(tmp_path, [_NAME]))
    assert code == 0, err
    counts = _counts(out)
    assert counts["searches_reconstructed"] == 1
    entry = cache_store.read_entry(
        cache_dir, _search_key(_NAME, post_form, "Bessarabian Collection", method="post"))
    record = entry["request"]
    assert record["method"] == "POST"
    assert record["data"] == {"query": _NAME, "db": "1"}
    assert record["params"] is None
    assert record["search_name"] == _NAME
    assert record["search_category"] == "Bessarabian Collection"


def test_missing_names_file_and_missing_cache_dir_exit_2(tmp_path, capsys):
    """Usage errors keep the sibling subcommands' exit-2 convention: a
    nonexistent names file, a missing --names-file, and a missing cache
    dir all exit 2."""
    cache_dir = tmp_path / "cache"
    _build_cache(cache_dir)
    code, _out, err = _run(capsys, cache_dir, tmp_path / "absent.txt")
    assert code == 2
    assert "names file does not exist" in err

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["cache", "reconstruct", "--cache-dir", str(cache_dir)])
    assert excinfo.value.code == 2  # argparse: --names-file is required
    capsys.readouterr()

    code, _out, err = _run(capsys, tmp_path / "nope", _names_file(tmp_path, [_NAME]))
    assert code == 2
    assert "cache directory does not exist" in err


def test_search_page_with_no_parseable_form_exits_1(tmp_path, capsys):
    """A cached search page whose HTML holds no form is a cache-state
    error (exit 1), not a crash and not a fetch."""
    cache_dir = tmp_path / "cache"
    _write_entry(
        cache_dir, cache_store.cache_key("GET", ODESSA_SEARCH_PAGE),
        ODESSA_SEARCH_PAGE, "<html><body>no form here</body></html>",
    )
    code, _out, err = _run(capsys, cache_dir, _names_file(tmp_path, [_NAME]))
    assert code == 1
    assert "no parseable search form" in err