"""Guards for the four architectural invariants, named.

Every test in this file names the invariant it guards, in the test's own
name (`test_inv_01_...`), so a `pytest -q` failure's one-line summary
already says which architectural rule broke -- not just which symptom
appeared. The assert messages quote `invariants.py`'s own `statement` and
`consequence` text for the same invariant, rather than restating it here
ad-hoc: `invariants.py` is now the single place these rules live.

This file does not restate what each invariant *is* -- that's
`odessa_tool/invariants.py`'s job. It only proves that breaking one is
caught, and caught by name.
"""

from __future__ import annotations

import ast
import logging
from pathlib import Path

from odessa_tool import crawl, invariants
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

# -- INV-01 scenario: a two-family document, its own synthetic names -------
#
# Shaped like tests/test_crawl_document_reuse.py's fixture (crawl root
# matches the first sheet; a person reached from that first sheet -- a
# father -- is the husband of the second sheet further down the same
# document) but with its own surnames/given names so the two files never
# share scenario data.
_DOC_URL = "https://example.invalid/rehberg.txt"
_TEXT = (
    "husband:   Rehberg         Wilhelm           11 Mar 1889 Rehberg\n"
    "wife:      Kessler         Elisabeth          2 Sep 1891 Kandel\n"
    "father:    Rehberg         Gustav             4 Jan 1861 Rehberg\n"
    "mother:    Vogt            Christine          9 Apr 1864 Sarata\n"
    "\n"
    "husband:   Rehberg         Gustav             4 Jan 1861 Rehberg    m. 3 Jun 1885 in Rehberg\n"
    "wife:      Baumann         Rosine             6 Jul 1863 Sarata\n"
    "children:                  Emil              17 Oct 1887 Rehberg\n"
    "father:    Rehberg         Konrad            15 Feb 1832 Rehberg\n"
    "mother:    Adler           Barbara           20 Nov 1835 Kandel\n"
)
# What the search result alone shows -- the matched line, not the sheet.
_SNIPPET = "father:    Rehberg         Gustav             4 Jan 1861 Rehberg\n"


def _run(monkeypatch):
    """Crawl-stub scaffolding shared by this file's behavioural guards
    (D-11): monkeypatch the three crawl.* entry points a real crawl uses
    for network access, so no session is ever exercised and no request
    leaves the process. A fifth copy of this idiom (every tests/test_crawl_*.py
    file carries its own) is the accepted cost of not promoting a shared
    fixture into conftest.py this phase."""
    fetches: list[str] = []

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(
        crawl, "search_all_categories",
        lambda session, fc, given, surname, logger, vf, mh, state=None: [
            SearchHit(document_url=_DOC_URL, snippet=_SNIPPET)
        ],
    )

    def fake_fetch_document(session, url, logger):
        fetches.append(url)
        return _TEXT

    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Wilhelm", surname="Rehberg",
        max_tree_search_depth=3, max_requests=100, contact="test@example.invalid",
        use_cache=False, cache_dir=None,
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_invariants"))
    return graph, fetches


def test_inv_01_a_document_is_re_read_for_every_subject_that_finds_it(monkeypatch):
    graph, fetches = _run(monkeypatch)

    # First half: the people named only on the second sheet -- reached via
    # Gustav, who was discovered from the first sheet -- are present. If
    # the document were consumed once by whoever found it first (Wilhelm),
    # Gustav's own second family below would never be read.
    names = {p.display_name() for p in graph.people()}
    assert "Gustav Rehberg" in names, invariants.INV_01.consequence
    assert "Rosine Baumann" in names, invariants.INV_01.consequence
    assert "Emil Rehberg" in names, invariants.INV_01.consequence

    # Second half: that re-read cost no request, no delay and no budget
    # slot -- the document was fetched exactly once across the whole run.
    assert fetches.count(_DOC_URL) == 1, (
        f"{invariants.INV_01.statement} {invariants.INV_01.consequence}"
    )


def test_inv_01_guard_is_unaffected_by_the_autouse_memo_clearing_fixture(monkeypatch):
    """tests/conftest.py's autouse clear_memos fixture clears three
    per-call lru_caches (normalize_name, registers._parse_rows,
    extraction._segment_family_group_sheets) before and after every test.
    document_texts, the dict INV-01 is actually about, is a per-run dict
    local to crawl.run_crawl, not one of those caches -- so the two are
    orthogonal by construction. Proved here rather than assumed: this
    guard's fetch count must be identical whether it runs alone or as
    part of the full suite, and the full suite runs under the same
    autouse fixture as every other test in this file, so simply running
    inside the suite is the proof."""
    _, fetches = _run(monkeypatch)
    assert fetches.count(_DOC_URL) == 1


def test_inv_04_the_soft_budget_bound_is_the_arithmetic_the_docstrings_state():
    """Pure-function test, deliberately separate from any crawl-level
    INV-04 guard: it asserts soft_budget_overshoot() against the two
    concrete figures README.md still states in prose (a deliberate
    exception -- it's the user manual, and a user can't be sent to a
    Python module to learn what --max-requests costs). Plan 02-03
    repointed odessa_tool/config.py's CrawlConfig docstring and
    odessa_tool/http_client.py's allow_over_budget comment at this module
    instead of restating the arithmetic, which is why this assertion is
    what keeps README.md's copy honest now. Both figures agree with the
    function as written: 42 for the default all-16-categories/10-document
    shape, and 12 for the single-category shape -- confirmed by reading
    README.md before writing these assertions, not merely assumed."""
    # The default shape: all 16 categories, both name orders, 10
    # documents per person.
    assert invariants.soft_budget_overshoot(16, 10) == 42, invariants.INV_04.statement

    # The single-category shape.
    assert invariants.soft_budget_overshoot(1, 10) == 12, invariants.INV_04.statement

    # The empty case: a run that never searched a category and never
    # fetched a document has no permitted overshoot at all -- the
    # function must say 0 rather than special-casing or clamping.
    assert invariants.soft_budget_overshoot(0, 0) == 0, invariants.INV_04.statement

    # The step either side of a pinned value: one more searched category
    # costs exactly two more permitted requests, because each category is
    # searched in both name orders. Two adjacent pairs, not one lucky
    # point, so the factor is pinned rather than coincidental.
    assert (
        invariants.soft_budget_overshoot(3, 7) - invariants.soft_budget_overshoot(2, 7) == 2
    ), invariants.INV_04.statement
    assert (
        invariants.soft_budget_overshoot(9, 4) - invariants.soft_budget_overshoot(8, 4) == 2
    ), invariants.INV_04.statement

    # An arbitrary non-round pair: exact integer arithmetic, no division
    # anywhere in the function, so there is no rounding, tie-breaking or
    # overflow contract to state -- made explicit here rather than left
    # implied.
    result = invariants.soft_budget_overshoot(5, 3)
    assert result == 13, invariants.INV_04.statement
    assert isinstance(result, int), invariants.INV_04.statement


# -- INV-03 scenario 1: a chronological rejection, its own synthetic ------
# family (mirrors tests/test_crawl_sanity.py's shape, not its data).
#
# Emil born 1856. Bruno's birth year (1865) is only a 9y gap -- below
# sanity.MIN_PARENT_CHILD_GAP_YEARS (12) -- so he must be rejected as an
# implausible child. Adele (1888, a 32y gap) is comfortably plausible.
# Clara carries no birth year at all and must still be linked normally --
# proving the rejection is caused by conflicting data, never by its
# absence.
_INV03_CHRONO_DOC_URL = "https://example.invalid/falk_family.txt"
_INV03_CHRONO_FAMILY_SHEET_TEXT = (
    "husband:   Falk            Emil              5 Mar 1856 Sarata\n"
    "wife:      Voigt           Luise            12 Jun 1860 Sarata\n"
    "children:  Adele                             1888 Sarata\n"
    "           Bruno                              1865 Sarata\n"
    "           Clara\n"
)


def test_inv_03_a_rejected_chronological_edge_keeps_the_person_a_node_and_a_note(monkeypatch):
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        if (given, surname) == ("Emil", "Falk"):
            return [SearchHit(document_url=_INV03_CHRONO_DOC_URL, snippet=_INV03_CHRONO_FAMILY_SHEET_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _INV03_CHRONO_FAMILY_SHEET_TEXT if url == _INV03_CHRONO_DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Emil", surname="Falk",
        max_tree_search_depth=2, max_requests=50, contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Bruno" in people_by_given, (
        f"the implausible child must still get a Person/GEDCOM entry. "
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert "Adele" in people_by_given
    assert "Clara" in people_by_given
    bruno = people_by_given["Bruno"]
    adele = people_by_given["Adele"]
    clara = people_by_given["Clara"]

    def relationships_touching(person_id: str) -> set:
        return {
            (rel.type, rel.person_a, rel.person_b)
            for rel in graph.relationships()
            if person_id in (rel.person_a, rel.person_b)
        }

    assert not relationships_touching(bruno.id), (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert relationships_touching(adele.id), (
        "the plausible sibling must still be linked, or this guard would pass by "
        f"rejecting everyone. {invariants.INV_03.statement}"
    )
    assert relationships_touching(clara.id), (
        "a child with no birth year at all must be linked normally -- a rejection "
        f"must be caused by conflicting data, never by its absence. {invariants.INV_03.consequence}"
    )

    # Note wording confirmed at odessa_tool/crawl.py:317.
    assert any("Not linked as parent-child" in note for note in bruno.notes), (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )

    assert ("Bruno", "Falk") not in search_calls, (
        f"a rejected person must never be walked further. {invariants.INV_03.consequence}"
    )
    assert ("Adele", "Falk") in search_calls, (
        "the plausible sibling must still be searched, or this guard would pass by rejecting everyone."
    )


# -- INV-03 scenario 2: a structural rejection, its own synthetic --------
# families (mirrors tests/test_crawl_structural.py's shape, not its data).
#
# Two unrelated families that both happen to have a "Woltdammmann" husband
# and a child named "Ida" -- name-only identity matching collapses both
# "Ida Woltdammmann" children into one Person, so the second sheet's parents
# would be a 3rd and 4th distinct parent for the same child. Ida's own
# birth year+place is deliberately identical in both sheets so the
# identity-conflict check doesn't split them apart first -- this guard is
# specifically about the too-many-parents check.
_INV03_STRUCT_DOC_A_URL = "https://example.invalid/bergmann_a.txt"
_INV03_STRUCT_DOC_B_URL = "https://example.invalid/bergmann_b.txt"
_INV03_STRUCT_FAMILY_A_TEXT = (
    "husband:   Woltdammmann        Hans             1 Jan 1870 Arzis\n"
    "wife:      Klein           Marta            1 Jan 1873 Arzis\n"
    "children:                  Ida              1 Jan 1900 Arzis\n"
)
_INV03_STRUCT_FAMILY_B_TEXT = (
    "husband:   Woltdammmann        Paul             1 Jan 1868 Teplitz\n"
    "wife:      Sauer           Lina             1 Jan 1871 Teplitz\n"
    "children:                  Ida              1 Jan 1900 Arzis\n"
)


def test_inv_03_a_rejected_structural_edge_keeps_the_person_a_node_and_a_note(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Ida", "Woltdammmann"):
            return [
                SearchHit(document_url=_INV03_STRUCT_DOC_A_URL, snippet=_INV03_STRUCT_FAMILY_A_TEXT),
                SearchHit(document_url=_INV03_STRUCT_DOC_B_URL, snippet=_INV03_STRUCT_FAMILY_B_TEXT),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {
            _INV03_STRUCT_DOC_A_URL: _INV03_STRUCT_FAMILY_A_TEXT,
            _INV03_STRUCT_DOC_B_URL: _INV03_STRUCT_FAMILY_B_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Ida", surname="Woltdammmann",
        max_tree_search_depth=1, max_requests=50, contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger)

    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Ida" in people_by_given, (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    ida = people_by_given["Ida"]

    parents_of_ida = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == ida.id
    }
    assert len(parents_of_ida) == 2, (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert people_by_given["Hans"].id in parents_of_ida
    assert people_by_given["Marta"].id in parents_of_ida

    # Both rejected parents still get a Person/GEDCOM entry -- the
    # rejection is of the edge, never of the person.
    assert "Paul" in people_by_given, (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert "Lina" in people_by_given, (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )
    assert people_by_given["Paul"].id not in parents_of_ida
    assert people_by_given["Lina"].id not in parents_of_ida

    # Note wording confirmed at odessa_tool/graph.py:609.
    assert any("2 recorded parents" in note for note in ida.notes), (
        f"{invariants.INV_03.statement} {invariants.INV_03.consequence}"
    )


# -- INV-02 structural half: an import denylist scoped to the identity ---
# path (D-01, D-02), with its bite proved rather than assumed (D-04).
# Entirely module-private to this file (D-10): nothing goes into
# odessa_tool/invariants.py, and nothing goes into tests/fixtures/ -- a
# committed .py that deliberately imports a banned library reads as wrong
# code someone Mueller later "fix".

# Exactly the two modules on the identity path, resolved the way
# tests/conftest.py resolves FIXTURES_DIR. Explicit and not derived
# transitively from first-party imports -- the crawl is interconnected
# enough that a transitive closure would sweep in most of the package,
# which is the whole-package denylist D-02/D-03 rejected. Extending the
# identity path must be a visible edit to this list.
_IDENTITY_PATH_MODULES: list[Path] = [
    Path(__file__).parent.parent / "odessa_tool" / "normalization.py",
    Path(__file__).parent.parent / "odessa_tool" / "graph.py",
]

# The six library names D-02 names as fuzzy/edit-distance matchers.
_DENYLISTED_IMPORTS = {"difflib", "rapidfuzz", "fuzzywuzzy", "Levenshtein", "jellyfish", "phonetics"}

# The three call shapes D-02 names.
_DENYLISTED_CALLS = {"SequenceMatcher", "get_close_matches", "ratio"}


def _find_denylisted_identity_imports(module_path: Path) -> list[str]:
    """Read ``module_path``'s source and walk its AST for an import of, or
    a call into, a fuzzy/edit-distance matching library (INV-02). Returns
    one human-readable finding per hit, or an empty list for a clean
    module -- never raising on a module with no imports at all.

    Deliberately an AST walk, never a regex over the file text (D-03): a
    regex fires on any mention of the banned name, including the comment
    explaining why it is banned, and a guard that trips on its own
    explanation is friction that gets it deleted."""
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(module_path))
    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _DENYLISTED_IMPORTS:
                    findings.append(f"{module_path}: imports denylisted library {alias.name!r}")
        elif isinstance(node, ast.ImportFrom):
            module_name = node.module or ""
            root = module_name.split(".")[0]
            if root in _DENYLISTED_IMPORTS:
                findings.append(f"{module_path}: imports from denylisted library {module_name!r}")
            for alias in node.names:
                if alias.name in _DENYLISTED_CALLS:
                    findings.append(
                        f"{module_path}: imports denylisted call shape {alias.name!r} from {module_name!r}"
                    )
        elif isinstance(node, ast.Call):
            func = node.func
            name = None
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name in _DENYLISTED_CALLS:
                findings.append(f"{module_path}: calls denylisted shape {name!r}")
    return findings


def test_inv_02_the_import_denylist_checker_fires_on_a_module_that_violates_it(tmp_path):
    """D-04's permanent proof that the checker bites, with no production
    code mutated: a synthetic module written into pytest's tmp_path,
    never a committed fixture."""
    violating = tmp_path / "violating_module.py"
    violating.write_text(
        "import difflib\n"
        "\n"
        "def fuzzy_match(a, b):\n"
        "    return difflib.SequenceMatcher(None, a, b).ratio()\n",
        encoding="utf-8",
    )
    findings = _find_denylisted_identity_imports(violating)
    assert findings, "a module importing difflib and calling SequenceMatcher/.ratio() must not pass silently"
    assert any("difflib" in finding for finding in findings)

    clean = tmp_path / "clean_module.py"
    clean.write_text("VALUE = 1\n", encoding="utf-8")
    assert _find_denylisted_identity_imports(clean) == [], (
        "a module with no imports at all must return a real empty verdict, not raise"
    )


def test_inv_02_the_identity_path_imports_no_fuzzy_matching_library():
    assert _IDENTITY_PATH_MODULES, (
        f"the identity-path tripwire has nothing to check. {invariants.INV_02.consequence}"
    )
    for module_path in _IDENTITY_PATH_MODULES:
        assert module_path.exists(), (
            f"{module_path} does not exist -- a tripwire pointed at a path that no longer "
            f"exists passes silently and impersonates protection. {invariants.INV_02.consequence}"
        )
    for module_path in _IDENTITY_PATH_MODULES:
        findings = _find_denylisted_identity_imports(module_path)
        assert findings == [], (
            f"{invariants.INV_02.statement} {invariants.INV_02.consequence} Findings: {findings}"
        )


# -- INV-02 behavioural half: two same-named people with different ------
# birth data stay two distinct Person nodes (shaped like
# tests/test_crawl_identity_conflict.py, not its data).
#
# Gustav Herzog's grandmother "Amalie Reich" -- born 1882 in Sarata.
_INV02_DOC_B_URL = "https://example.invalid/herzog_family.txt"
_INV02_DOC_B_TEXT = (
    "husband:   Herzog          Gustav           1 Jan 1905 Kulm\n"
    "wife:      Falk          Ida              1 Jan 1907 Kulm\n"
    "father:    Herzog          Adolf            1 Jan 1880 Sarata\n"
    "mother:    Reich           Amalie           1 Jan 1882 Sarata\n"
)
# A completely unrelated "Amalie Reich" -- born 1862 in Glueckstal, wife
# of Ludwig Kessler, with her own child Otto.
_INV02_DOC_A_URL = "https://example.invalid/kessler_family.txt"
_INV02_DOC_A_TEXT = (
    "husband:   Kessler         Ludwig           1 Jan 1858 Kassel\n"
    "wife:      Reich           Amalie           1 Jan 1862 Glueckstal\n"
    "children:                  Otto             1 Jan 1888 Kassel\n"
)


def test_inv_02_two_same_named_people_with_different_birth_data_stay_distinct(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Gustav", "Herzog"):
            return [SearchHit(document_url=_INV02_DOC_B_URL, snippet=_INV02_DOC_B_TEXT)]
        if (given, surname) == ("Amalie", "Reich"):
            return [SearchHit(document_url=_INV02_DOC_A_URL, snippet=_INV02_DOC_A_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return {_INV02_DOC_A_URL: _INV02_DOC_A_TEXT, _INV02_DOC_B_URL: _INV02_DOC_B_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gustav", surname="Herzog",
        max_tree_search_depth=1, max_requests=50, contact="test@example.invalid",
    )
    logger = logging.getLogger("test_invariants")
    graph = crawl.run_crawl(config, logger)

    reichs = [p for p in graph.people() if p.primary_given == "Amalie" and p.primary_surname == "Reich"]
    assert len(reichs) == 2, (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )

    grandmother = next(p for p in reichs if p.birth_place == "Sarata")
    kessler_wife = next(p for p in reichs if p.birth_place == "Glueckstal")
    assert grandmother.birth_year == "1 Jan 1882"
    assert kessler_wife.birth_year == "1 Jan 1862"

    # Note wording confirmed at odessa_tool/graph.py:291.
    assert any("kept distinct" in note for note in kessler_wife.notes), (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )

    gustav = next(p for p in graph.people() if p.primary_given == "Gustav" and p.primary_surname == "Herzog")
    otto = next(p for p in graph.people() if p.primary_given == "Otto")

    gustavs_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == gustav.id
    }
    ottos_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == otto.id
    }
    assert grandmother.id in gustavs_parents, (
        f"{invariants.INV_02.statement} {invariants.INV_02.consequence}"
    )
    assert kessler_wife.id not in gustavs_parents, (
        "the two Amalies' parent sets must be disjoint, or one has silently absorbed the "
        f"other's family. {invariants.INV_02.consequence}"
    )
    assert kessler_wife.id in ottos_parents
    assert grandmother.id not in ottos_parents, (
        "the two Amalies' parent sets must be disjoint, or one has silently absorbed the "
        f"other's family. {invariants.INV_02.consequence}"
    )
