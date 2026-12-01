"""Tests for ``scripts/generate_relative_names.py``.

The generator turns an operator review export into the gitignored exact
given+family relatives list. Its output is personal data, so every fixture
here uses names from the committed synthetic pool and the assertions check
line presence, not the generator's stdout (which must stay name-free).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
GENERATOR_PATH = REPO_ROOT / "scripts" / "generate_relative_names.py"


def _load_generator():
    spec = importlib.util.spec_from_file_location(
        "generate_relative_names_under_test", GENERATOR_PATH
    )
    assert spec is not None and spec.loader is not None, (
        f"the generator must exist at {GENERATOR_PATH}"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


generator = _load_generator()


def _review(path: Path, people: list[dict]) -> Path:
    path.write_text(json.dumps({"people": people}), encoding="utf-8")
    return path


def _lines(path: Path) -> list[str]:
    return [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]


def test_writes_every_given_family_combination_and_every_family_name(tmp_path):
    review = _review(
        tmp_path / "review.json",
        [
            {
                "primary_given": "Karl",
                "primary_surname": "Mustermann",
                "given_names": ["Karl"],
                "surnames": ["Mustermann"],
            },
            {
                "primary_given": "Jakob",
                "primary_surname": "Musterfrau",
                "given_names": ["Jakob", "Karl"],
                "surnames": ["Musterfrau", "Weber"],
            },
            {
                "primary_given": "",
                "primary_surname": "Schmidt",
                "given_names": [],
                "surnames": ["Schmidt"],
            },
        ],
    )
    out = tmp_path / "personal_relatives.txt"

    assert generator.generate(review, out) == 0

    lines = _lines(out)
    expected = {
        "karl mustermann",
        "mustermann",
        "jakob musterfrau",
        "jakob weber",
        "karl musterfrau",
        "karl weber",
        "musterfrau",
        "weber",
        "schmidt",
    }
    assert len(lines) == len(set(lines)), "the output must be deduplicated"
    assert {line.casefold() for line in lines} == expected, (
        f"unexpected generated lines: {sorted(set(lines))}"
    )
    assert out.read_text(encoding="utf-8").startswith("# INV-05 exact")


def test_skips_placeholder_and_non_name_tokens(tmp_path):
    review = _review(
        tmp_path / "review.json",
        [
            {
                "primary_given": "Karl",
                "primary_surname": "___",
                "given_names": ["Karl"],
                "surnames": ["___"],
            },
            {
                "primary_given": "",
                "primary_surname": "unknown",
                "given_names": [],
                "surnames": ["unknown"],
            },
            {
                "primary_given": "Karl",
                "primary_surname": "",
                "given_names": ["Karl"],
                "surnames": [],
            },
            {
                "primary_given": "Karl",
                "primary_surname": "Mustermann",
                "given_names": ["Karl"],
                "surnames": ["Mustermann"],
            },
        ],
    )
    out = tmp_path / "personal_relatives.txt"

    assert generator.generate(review, out) == 0

    assert _lines(out) == ["Karl Mustermann", "Mustermann"], (
        "placeholder/non-name tokens must be skipped while real names remain; "
        f"got {_lines(out)!r}"
    )


def test_rejects_a_review_without_a_people_list(tmp_path, capsys):
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"documents": []}), encoding="utf-8")
    out = tmp_path / "personal_relatives.txt"

    assert generator.generate(review, out) == 2
    assert "no people list" in capsys.readouterr().err
    assert not out.exists()


def test_missing_review_exits_two_and_writes_nothing(tmp_path, capsys):
    out = tmp_path / "personal_relatives.txt"

    assert generator.generate(tmp_path / "absent.json", out) == 2
    assert "not found" in capsys.readouterr().err
    assert not out.exists()


def test_stdout_names_the_counts_but_never_a_name(tmp_path, capsys):
    review = _review(
        tmp_path / "review.json",
        [
            {
                "primary_given": "Karl",
                "primary_surname": "Mustermann",
                "given_names": ["Karl"],
                "surnames": ["Mustermann"],
            }
        ],
    )
    out = tmp_path / "personal_relatives.txt"

    assert generator.generate(review, out) == 0

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "2 name line(s)" in combined
    assert "1 distinct family names" in combined
    assert "Karl" not in combined and "Mustermann" not in combined, (
        "the generator must never print a name; the output file is the only "
        "place the names may appear."
    )
