"""``PersonGraphSurface`` cannot drift from the real ``PersonGraph``.

``odessa_tool/graph_surface.py`` declares, in one place, the state and the
methods the eight ``PersonGraph`` mixins share, so a type checker can resolve
a call one mixin makes into another. Those declarations are a copy of the real
thing, which means they can go stale: a renamed method, a changed signature or
a dropped attribute would leave the surface describing a ``PersonGraph`` that
no longer exists, and the checker would keep reporting success.

These tests are the guard. They compare the surface against the live class, so
the copy is checked rather than trusted:

* every method the surface declares still exists on ``PersonGraph``, with the
  identical signature;
* every attribute the surface declares is still created by
  ``PersonGraph.__init__``, with the identical annotation;
* every attribute a mixin re-declares carries the surface's annotation;
* the surface stays annotation-only at runtime -- no mixin actually inherits
  it, so the MRO and ``person_graph_source()`` are untouched.
"""

from __future__ import annotations

import ast
import inspect
import pathlib

import pytest

from odessa_tool.graph import PersonGraph
from odessa_tool.graph_surface import PersonGraphSurface

_GRAPH_PY = pathlib.Path(__file__).resolve().parents[1] / "odessa_tool" / "graph.py"

# The mixins composed into PersonGraph; each must stay a runtime-plain class.
_MIXINS = tuple(
    cls for cls in PersonGraph.__mro__
    if cls.__name__.endswith("Mixin")
)


def _surface_methods() -> dict[str, inspect.Signature]:
    """Every method the surface declares, by name."""
    out: dict[str, inspect.Signature] = {}
    for name, member in vars(PersonGraphSurface).items():
        if name.startswith("__") or not callable(member):
            continue
        out[name] = inspect.signature(member)
    return out


def _init_annotations() -> dict[str, str]:
    """``self.x: T = ...`` annotations inside ``PersonGraph.__init__``."""
    tree = ast.parse(_GRAPH_PY.read_text(encoding="utf-8"))
    cls = next(
        n for n in tree.body
        if isinstance(n, ast.ClassDef) and n.name == "PersonGraph"
    )
    init = next(
        n for n in cls.body
        if isinstance(n, ast.FunctionDef) and n.name == "__init__"
    )
    out: dict[str, str] = {}
    for node in ast.walk(init):
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Attribute)
            and isinstance(node.target.value, ast.Name)
            and node.target.value.id == "self"
        ):
            out[node.target.attr] = ast.unparse(node.annotation)
    return out


def test_the_surface_declares_some_methods_and_attributes():
    """A guard that never looks at anything proves nothing."""
    assert len(_surface_methods()) >= 60
    assert len(PersonGraphSurface.__annotations__) >= 40


@pytest.mark.parametrize("name", sorted(_surface_methods()))
def test_every_declared_method_matches_person_graph(name: str):
    assert hasattr(PersonGraph, name), (
        f"graph_surface declares {name!r}, which PersonGraph no longer has"
    )
    declared = _surface_methods()[name]
    real = inspect.signature(getattr(PersonGraph, name))
    assert declared == real, (
        f"{name}: graph_surface declares {declared}, PersonGraph has {real}"
    )


@pytest.mark.parametrize("name", sorted(PersonGraphSurface.__annotations__))
def test_every_declared_attribute_is_created_by_init(name: str):
    init = _init_annotations()
    assert name in init, (
        f"graph_surface declares {name!r}, which PersonGraph.__init__ never "
        "creates with an annotation; annotate it there so its type is pinned"
    )
    assert PersonGraphSurface.__annotations__[name] == init[name], (
        f"{name}: graph_surface says "
        f"{PersonGraphSurface.__annotations__[name]!r}, __init__ says "
        f"{init[name]!r}"
    )


@pytest.mark.parametrize("mixin", _MIXINS, ids=lambda cls: cls.__name__)
def test_every_mixin_redeclaration_matches_the_surface(mixin: type):
    surface = PersonGraphSurface.__annotations__
    for name, annotation in inspect.get_annotations(mixin).items():
        assert surface.get(name) == annotation, (
            f"{mixin.__name__}.{name} is declared {annotation!r}, the surface "
            f"says {surface.get(name)!r}"
        )


def test_the_surface_is_not_inherited_at_runtime():
    """The checker sees the base; the interpreter must not.

    Each mixin binds ``_Surface`` to ``object`` outside ``TYPE_CHECKING``, so
    composing them changes neither the MRO nor what
    ``person_graph_source()`` reads.
    """
    assert _MIXINS, "no mixins found on PersonGraph"
    for mixin in _MIXINS:
        assert mixin.__bases__ == (object,), (
            f"{mixin.__name__} inherits {mixin.__bases__} at runtime; the "
            "surface must stay TYPE_CHECKING-only"
        )
    assert PersonGraphSurface not in PersonGraph.__mro__
