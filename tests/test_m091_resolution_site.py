"""Source-pinned guard for the M091/S01 divergence finding.

The register parent-pair scatter (recorded name-free in
``docs/open_tasks.md`` section 107, reproduced in section 106) has one
resolution site that explains it: the register row emits **two**
``ParentChildFact`` objects -- one father-side, one mother-side, each
carrying the row's ``co_parent_name`` -- and the primary child-identity
computation in ``crawl.process_search_hit`` resolves each of those facts
*independently* through
``PersonGraph.resolve_child_identity_suffix_for_parent_conflict`` while
passing only the single parent id of the fact being processed. The record's
parent PAIR (``parent_pair_ids`` + ``parent_pair_statements``) is passed at
only one call site, the separate third-parent-rejection split further down
the same function.

These properties are what M091/S02-S03 must change, so they are pinned
here from source (AST / ``inspect``), never from line numbers:

* the resolver still accepts the record parent-pair contract;
* ``crawl.py`` has at least one call site that passes ``parent_pair_ids``
  and at least one that does not (the divergence itself);
* the sole pair-aware call site is guarded by the third-parent-rejection
  condition -- i.e. it is not the primary child-suffix computation;
* ``registers.register_candidates`` emits both a father and a mother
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


def test_resolver_still_accepts_the_record_parent_pair_contract() -> None:
    parameters = inspect.signature(
        PersonGraph.resolve_child_identity_suffix_for_parent_conflict,
    ).parameters
    assert "parent_pair_ids" in parameters
    assert "parent_pair_statements" in parameters


def test_crawl_has_both_a_pair_aware_and_a_single_parent_call_site() -> None:
    tree = ast.parse(_CRAWL_SOURCE.read_text(encoding="utf-8"))
    calls = _resolver_calls(tree)

    pair_aware = [call for call in calls if "parent_pair_ids" in _keyword_names(call)]
    single_parent = [
        call for call in calls if "parent_pair_ids" not in _keyword_names(call)
    ]

    assert pair_aware, "no pair-aware resolver call site in crawl.py"
    assert single_parent, "no single-parent resolver call site in crawl.py"
    # Every resolver call takes the fact's own parent id positionally; the
    # divergence is the missing pair, never a missing parent.
    assert all(len(call.args) >= 4 for call in calls)
    # The pair-aware site passes both halves of the record contract.
    for call in pair_aware:
        assert {"parent_pair_ids", "parent_pair_statements"} <= _keyword_names(call)


def test_only_the_third_parent_rejection_site_is_pair_aware() -> None:
    """The pair-aware call sits under the third-parent-rejection condition,
    so the primary per-fact child-suffix computation keeps the single-parent
    call -- the mechanism the scatter needs."""
    tree = ast.parse(_CRAWL_SOURCE.read_text(encoding="utf-8"))
    pair_calls = {
        id(call)
        for call in _resolver_calls(tree)
        if "parent_pair_ids" in _keyword_names(call)
    }

    guarded: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test_names = {
            sub.id
            for sub in ast.walk(node.test)
            if isinstance(sub, ast.Name)
        }
        if "third_parent_rejection" not in test_names:
            continue
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and id(sub) in pair_calls:
                guarded.add(id(sub))

    assert pair_calls, "no pair-aware resolver call site to pin"
    assert guarded == pair_calls, (
        "a pair-aware resolver call site is not under the "
        "third_parent_rejection guard"
    )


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


def test_pair_aware_detection_ignores_a_single_parent_call() -> None:
    tree = ast.parse(
        "def f(graph, a, b, c, d):\n"
        "    graph." + _RESOLVER + "(a, b, c, d, None, None)\n"
    )
    calls = _resolver_calls(tree)

    assert len(calls) == 1
    assert "parent_pair_ids" not in _keyword_names(calls[0])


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
