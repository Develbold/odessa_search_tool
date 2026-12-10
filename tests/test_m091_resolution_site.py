"""Source-pinned guard for the M091 child-identity resolution sites.

The register parent-pair scatter (recorded name-free in
``docs/open_tasks.md`` section 107, reproduced in section 106) had one
resolution shape that explained it: the register row emits **two**
``ParentChildFact`` objects -- one father-side, one mother-side, each
carrying the row's ``co_parent_name`` -- and the primary child-identity
computation in ``crawl.process_search_hit`` resolved each of those facts
*independently* through
``PersonGraph.resolve_child_identity_suffix_for_parent_conflict`` while
passing only the single parent id of the fact being processed. The record's
parent PAIR (``parent_pair_ids`` + ``parent_pair_statements``) was passed at
only one call site, the separate third-parent-rejection split further down
the same function.

M091/S02 moved the pair contract to that primary site. These properties are
what M091/S03 continues from, so they are pinned here from source (AST /
``inspect``), never from line numbers:

* the resolver still accepts the record parent-pair contract;
* ``crawl.py`` now has exactly **two** pair-aware call sites and exactly
  **one** single-parent call site;
* of the two pair-aware sites, only one sits under the
  third-parent-rejection condition; the other is the primary per-fact
  child-suffix computation inside the ``parent_child_facts`` loop;
* the remaining single-parent site is the family-sheet child suffix inside
  the ``children_parents`` path of the ``person_facts`` loop;
* ``registers.register_candidates`` still emits both a father and a mother
  ParentChildFact per register row, each with ``co_parent_name``.

Offline and synthetic only; the module reads the two source files and the
resolver signature, no network, no corpus, no names (INV-05).
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from odessa_tool import crawl, registers
from odessa_tool.graph import PersonGraph

_RESOLVER = "resolve_child_identity_suffix_for_parent_conflict"
_REGISTER_ENTRY = "register_candidates"
_PCF_LOOP_ITER = "extraction.parent_child_facts"
_FAMILY_SHEET_LOOP_MARKER = "children_parents.get"
_THIRD_PARENT_GUARD = "third_parent_rejection"


def _source_path(module) -> Path:
    """A module's source file, failing loudly when it is not on disk.

    ``inspect.getsourcefile`` returns ``None`` for a source-less install
    (e.g. a zipped/bytecode-only artifact); ``Path(None)`` would raise a
    bare TypeError far from the cause, so name the missing module instead.
    """
    source_file = inspect.getsourcefile(module)
    assert source_file is not None, (
        f"no source file for {module.__name__}: source-pinned test cannot run"
    )
    return Path(source_file)


_CRAWL_SOURCE = _source_path(crawl)
_REGISTERS_SOURCE = _source_path(registers)


def _resolver_calls(tree: ast.AST) -> list[ast.Call]:
    """Every ``graph.<resolver>(...)`` call in a parsed module."""
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == _RESOLVER
    ]


def _keyword_names(call: ast.Call) -> set[str]:
    return {keyword.arg for keyword in call.keywords if keyword.arg is not None}


def _call_contexts(tree: ast.AST) -> list[tuple[ast.Call, list[ast.AST]]]:
    """Each resolver call paired with its enclosing ``for``/``if`` chain."""
    found: list[tuple[ast.Call, list[ast.AST]]] = []

    def visit(node: ast.AST, chain: list[ast.AST]) -> None:
        for child in ast.iter_child_nodes(node):
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == _RESOLVER
            ):
                found.append((child, list(chain)))
            if isinstance(child, (ast.For, ast.If)):
                visit(child, chain + [child])
            else:
                visit(child, chain)

    visit(tree, [])
    return found


def _loop_iters(chain: list[ast.AST]) -> list[str]:
    return [
        ast.unparse(node.iter) for node in chain if isinstance(node, ast.For)
    ]


def _is_third_parent_guarded(chain: list[ast.AST]) -> bool:
    return any(
        isinstance(node, ast.If) and _THIRD_PARENT_GUARD in ast.unparse(node.test)
        for node in chain
    )


def _classify_resolver_sites(source: str) -> dict[str, list[int]]:
    """Bucket every resolver call by pair contract and enclosing structure.

    * ``pair_primary`` -- passes the record pair and is NOT under the
      third-parent-rejection guard (the primary child-suffix computation);
    * ``pair_guarded`` -- passes the record pair under that guard;
    * ``single_family_sheet`` -- no pair, inside the ``children_parents``
      path (the family-sheet child suffix);
    * ``single_other`` -- no pair anywhere else (a divergence).
    """
    buckets: dict[str, list[int]] = {
        "pair_primary": [],
        "pair_guarded": [],
        "single_family_sheet": [],
        "single_other": [],
    }
    for call, chain in _call_contexts(ast.parse(source)):
        pair_aware = "parent_pair_ids" in _keyword_names(call)
        if pair_aware:
            # Both halves of the record contract travel together.
            assert {"parent_pair_ids", "parent_pair_statements"} <= _keyword_names(
                call
            ), f"pair-aware call at line {call.lineno} passes only one half"
            key = "pair_guarded" if _is_third_parent_guarded(chain) else "pair_primary"
        else:
            family_sheet = any(
                _FAMILY_SHEET_LOOP_MARKER in text for text in _loop_iters(chain)
            )
            key = "single_family_sheet" if family_sheet else "single_other"
        buckets[key].append(call.lineno)
    return buckets


def _assert_site_shape(source: str) -> None:
    buckets = _classify_resolver_sites(source)
    assert len(buckets["pair_primary"]) == 1, (
        "expected exactly one unguarded pair-aware resolver site "
        f"(the primary child-suffix call), got {buckets['pair_primary']}"
    )
    assert len(buckets["pair_guarded"]) == 1, (
        "expected exactly one pair-aware site under the "
        f"third_parent_rejection guard, got {buckets['pair_guarded']}"
    )
    assert len(buckets["single_family_sheet"]) == 1, (
        "expected exactly one single-parent site in the children_parents "
        f"path, got {buckets['single_family_sheet']}"
    )
    assert not buckets["single_other"], (
        "unexpected single-parent resolver site(s) outside the family-sheet "
        f"child suffix: {buckets['single_other']}"
    )


def _loop_sex_constants(loop: ast.For) -> set[str]:
    """The ``"M"``/``"F"`` literals the loop uses for the parent's sex.

    REG-FM states the sex in the iterated tuple (``(father, "M", True)``);
    REG-P states it in the fact's ``parent_sex`` keyword
    (``"M" if inferred else "F"``). Both are covered by collecting the
    string literals of the iter expression plus the ``parent_sex`` value.
    """
    nodes: list[ast.AST] = [loop.iter]
    for node in ast.walk(loop):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "ParentChildFact":
                for keyword in node.keywords:
                    if keyword.arg == "parent_sex":
                        nodes.append(keyword.value)
    found: set[str] = set()
    for node in nodes:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and sub.value in {"M", "F"}:
                found.add(sub.value)
    return found


def _per_row_parent_child_loops(source: str | None = None) -> list[ast.For]:
    """Two-element parent loops inside ``register_candidates`` that append
    one ``ParentChildFact`` per iteration."""
    text = (
        _REGISTERS_SOURCE.read_text(encoding="utf-8") if source is None else source
    )
    tree = ast.parse(text)
    entries = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == _REGISTER_ENTRY
    ]
    assert entries, f"no {_REGISTER_ENTRY} function in the parsed source"
    loops: list[ast.For] = []
    for node in ast.walk(entries[0]):
        if not isinstance(node, ast.For) or not isinstance(node.iter, ast.Tuple):
            continue
        if len(node.iter.elts) != 2:
            continue
        appends = [
            sub
            for sub in ast.walk(node)
            if isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Name)
            and sub.func.id == "ParentChildFact"
        ]
        if len(appends) == 1:
            loops.append(node)
    return loops


def _assert_loop_emits_both_parents(loop: ast.For) -> None:
    """One iteration emits one father-side and one mother-side fact."""
    unparsed = [ast.unparse(element).lower() for element in loop.iter.elts]
    father_sides = [text for text in unparsed if "father" in text]
    mother_sides = [text for text in unparsed if "mother" in text]
    assert len(father_sides) == 1 and len(mother_sides) == 1, (
        f"loop at line {loop.lineno} is not one father side + one mother side: "
        f"{unparsed}"
    )
    assert _loop_sex_constants(loop) == {"M", "F"}, (
        f"loop at line {loop.lineno} does not state both parent sexes"
    )
    fact_call = next(
        sub
        for sub in ast.walk(loop)
        if isinstance(sub, ast.Call)
        and isinstance(sub.func, ast.Name)
        and sub.func.id == "ParentChildFact"
    )
    assert "co_parent_name" in _keyword_names(fact_call), (
        f"loop at line {loop.lineno} emits a fact without the record's "
        "co_parent_name"
    )


# --- the pinned shape -------------------------------------------------------


def test_resolver_still_accepts_the_record_parent_pair_contract() -> None:
    parameters = inspect.signature(
        PersonGraph.resolve_child_identity_suffix_for_parent_conflict,
    ).parameters
    assert "parent_pair_ids" in parameters
    assert "parent_pair_statements" in parameters


def test_two_sites_are_pair_aware_and_exactly_one_is_single_parent() -> None:
    calls = _resolver_calls(ast.parse(_CRAWL_SOURCE.read_text(encoding="utf-8")))

    pair_aware = [call for call in calls if "parent_pair_ids" in _keyword_names(call)]
    single_parent = [
        call for call in calls if "parent_pair_ids" not in _keyword_names(call)
    ]

    assert len(pair_aware) == 2, (
        "expected the primary pcf-loop child-suffix site and the "
        f"third-parent-rejection site to be pair-aware, got {len(pair_aware)}"
    )
    assert len(single_parent) == 1, (
        "expected exactly one single-parent resolver site (the family-sheet "
        f"child suffix), got {len(single_parent)}"
    )
    # Every resolver call takes the fact's own parent id positionally; the
    # pair is additive, never a replacement for the parent.
    assert all(len(call.args) >= 4 for call in calls)


def test_primary_child_suffix_site_is_pair_aware_and_unguarded() -> None:
    """The primary per-fact child-suffix computation now carries the record
    pair, and it is NOT the third-parent-rejection split."""
    _assert_site_shape(_CRAWL_SOURCE.read_text(encoding="utf-8"))


def test_the_remaining_single_parent_site_is_the_family_sheet_child_suffix() -> None:
    tree = ast.parse(_CRAWL_SOURCE.read_text(encoding="utf-8"))
    single: list[tuple[ast.Call, list[ast.AST]]] = [
        (call, chain)
        for call, chain in _call_contexts(tree)
        if "parent_pair_ids" not in _keyword_names(call)
    ]

    assert len(single) == 1, f"expected one single-parent site, got {len(single)}"
    call, chain = single[0]
    iters = _loop_iters(chain)
    assert any(_FAMILY_SHEET_LOOP_MARKER in text for text in iters), (
        f"single-parent site at line {call.lineno} is not in the "
        f"children_parents path (enclosing loops: {iters})"
    )
    assert _PCF_LOOP_ITER not in iters, (
        "the pcf loop must not keep a single-parent resolver call"
    )


def _assignment_guards(source: str, target_name: str) -> list[str]:
    """The enclosing ``if`` tests of every assignment to ``target_name``."""
    guards: list[str] = []

    def visit(node: ast.AST, chain: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If):
                visit(child, chain + [ast.unparse(child.test)])
                continue
            if isinstance(child, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == target_name
                for target in child.targets
            ):
                guards.extend(chain)
            visit(child, chain)

    visit(ast.parse(source), [])
    return guards


def test_primary_pair_is_withheld_for_a_generation_correcting_row() -> None:
    """M091/S02 exception: a row whose mother cell picked the father's
    generation (M050/S04) keeps the historic single-parent resolution at the
    primary site, so its repair moves one child's edge instead of minting a
    duplicate child."""
    guards = _assignment_guards(
        _CRAWL_SOURCE.read_text(encoding="utf-8"), "primary_parent_pair_ids"
    )

    assert guards, "no guarded assignment to primary_parent_pair_ids in crawl.py"
    assert any("not father_generation_candidates" in test for test in guards), (
        "the primary parent pair is not withheld for generation-correcting "
        f"rows: {guards}"
    )


def test_assignment_guard_scan_ignores_an_unguarded_assignment() -> None:
    source = "def f():\n    primary_parent_pair_ids = None\n"

    assert _assignment_guards(source, "primary_parent_pair_ids") == []


def test_register_loop_emits_a_father_and_a_mother_fact_per_row() -> None:
    loops = _per_row_parent_child_loops()

    # Both register layouts that state separated parent columns emit their
    # parent facts from a per-row loop: REG-FM (Father + Mother columns)
    # and REG-P (one packed Parents column). Each loop is one fact per
    # iteration, so a row yields both halves of the record's couple.
    assert len(loops) >= 2, (
        f"expected >=2 per-row register parent loops, found {len(loops)}"
    )

    for loop in loops:
        _assert_loop_emits_both_parents(loop)


# --- negative surface: the detectors must reject the shapes they exclude ---


def _synthetic_loop(body: str) -> ast.For:
    module = ast.parse(
        "def register_candidates(row):\n"
        "    for parent_name, sex in " + body + ":\n"
        "        result.append(ParentChildFact(parent_name, sex=sex))\n"
    )
    return next(
        node
        for node in ast.walk(module)
        if isinstance(node, ast.For)
    )


def _synthetic_sites(primary: str, guarded: str, family_sheet: str = "") -> str:
    """A tiny module with the three site kinds spelled out as source."""
    return (
        "def process_search_hit(graph, extraction, variant_table, a, b, c, d, e):\n"
        "    for pcf in extraction.parent_child_facts:\n"
        "        s = " + primary + "\n"
        "        if third_parent_rejection and violation is not None:\n"
        "            s = " + guarded + "\n"
        "    for pf in extraction.person_facts:\n"
        "        for parent in children_parents.get((a, b), []):\n"
        "            s = " + family_sheet + "\n"
    )


_PAIR_CALL = (
    "graph." + _RESOLVER + "(a, b, variant_table, c, d, e, "
    "parent_pair_ids=ids, parent_pair_statements=statements)"
)
_SINGLE_CALL = "graph." + _RESOLVER + "(a, b, variant_table, c, d, e)"


def test_pair_aware_detection_ignores_a_single_parent_call() -> None:
    tree = ast.parse(
        "def f(graph, a, b, c, d):\n"
        "    graph." + _RESOLVER + "(a, b, c, d, None, None)\n"
    )
    calls = _resolver_calls(tree)

    assert len(calls) == 1
    assert "parent_pair_ids" not in _keyword_names(calls[0])


def test_site_shape_rejects_the_pre_s02_divergence() -> None:
    """The shape S02 replaced -- single-parent primary call, pair only under
    the guard -- must fail the pin."""
    source = _synthetic_sites(_SINGLE_CALL, _PAIR_CALL, _SINGLE_CALL)

    with pytest.raises(AssertionError, match="unguarded pair-aware"):
        _assert_site_shape(source)


def test_a_pair_aware_call_inside_the_guard_is_never_the_primary_site() -> None:
    """Placement decides the bucket: the guard alone cannot make a
    pair-aware call the primary child-suffix computation."""
    buckets = _classify_resolver_sites(
        _synthetic_sites(_SINGLE_CALL, _PAIR_CALL, _SINGLE_CALL)
    )

    assert buckets["pair_guarded"], "the guarded pair-aware site was not found"
    assert not buckets["pair_primary"], (
        f"guarded pair-aware call counted as primary: {buckets['pair_primary']}"
    )


def test_site_shape_rejects_a_stray_single_parent_site() -> None:
    source = (
        _synthetic_sites(_PAIR_CALL, _PAIR_CALL, _SINGLE_CALL)
        + "    s = " + _SINGLE_CALL + "\n"
    )

    with pytest.raises(AssertionError, match="unexpected single-parent resolver site"):
        _assert_site_shape(source)


def test_site_shape_accepts_the_s02_shape() -> None:
    _assert_site_shape(_synthetic_sites(_PAIR_CALL, _PAIR_CALL, _SINGLE_CALL))


def test_loop_pin_rejects_a_single_sex_loop() -> None:
    loop = _synthetic_loop("((row.father_name(), 'M'), (row.mother_name(), 'M'))")

    assert _loop_sex_constants(loop) == {"M"}
    with pytest.raises(AssertionError, match="both parent sexes"):
        _assert_loop_emits_both_parents(loop)


def test_loop_pin_rejects_a_loop_without_a_mother_side() -> None:
    loop = _synthetic_loop("((row.father_name(), 'M'), (row.father_name(), 'M'))")
    with pytest.raises(AssertionError, match="father side \\+ one mother side"):
        _assert_loop_emits_both_parents(loop)


def test_register_scan_fails_loudly_when_the_entry_function_is_absent() -> None:
    with pytest.raises(AssertionError, match=_REGISTER_ENTRY):
        _per_row_parent_child_loops("def something_else():\n    pass\n")
