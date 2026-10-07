"""Drift test: pyproject.toml dependency structure matches packaging contract."""

import pathlib

import pytest

tomllib = pytest.importorskip("tomllib")  # stdlib on 3.11+; skips honestly on 3.10

ROOT = pathlib.Path(__file__).parent.parent
PYPROJECT = ROOT / "pyproject.toml"


@pytest.fixture(scope="module")
def pyproject():
    return tomllib.loads(PYPROJECT.read_text())


def test_matplotlib_in_base_dependencies(pyproject):
    deps = pyproject["project"]["dependencies"]
    assert any(d.startswith("matplotlib") for d in deps), (
        "matplotlib must be a base dependency (not an optional extra)"
    )


def test_matplotlib_floor_version(pyproject):
    deps = pyproject["project"]["dependencies"]
    matplotlib_dep = next(d for d in deps if d.startswith("matplotlib"))
    assert ">=3.8" in matplotlib_dep, (
        f"matplotlib base dependency must specify >=3.8 floor, got: {matplotlib_dep!r}"
    )


def test_png_extra_absent(pyproject):
    optional = pyproject["project"].get("optional-dependencies", {})
    assert "png" not in optional, (
        "png extra must not exist; matplotlib is now a base dependency"
    )


def test_no_optional_extra_contains_matplotlib(pyproject):
    optional = pyproject["project"].get("optional-dependencies", {})
    for extra_name, deps in optional.items():
        for dep in deps:
            assert not dep.startswith("matplotlib"), (
                f"matplotlib found in optional extra '{extra_name}'; "
                "it must only appear in base dependencies"
            )


def test_networkx_in_base_dependencies(pyproject):
    deps = pyproject["project"]["dependencies"]
    assert any(d.startswith("networkx") for d in deps), (
        "networkx must remain a base dependency (renderer prerequisite)"
    )
