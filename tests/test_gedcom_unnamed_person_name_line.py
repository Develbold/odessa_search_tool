"""An unnamed person exports as a surname-only GEDCOM NAME, not a placeholder.

A death register row can record a child who existed and was never named --
a stillbirth, or a death within hours -- by writing a placeholder in the
child's OWN name column. That is the opposite of a placeholder in a parent
column (``tests/test_register_placeholder_parent_cells.py``, where minting a
person fabricates one from absent data): here the person is real, so the
node is right and INV-03 says keep it. Only the rendering changes: the
placeholder must not be written as the given name, ``? /Surname/``.

GEDCOM's own form for an unnamed person is the surname alone, which
``write_gedcom`` emits when the given part is absent. Presentation only:

- ``Person.display_name`` is deliberately NOT changed. The verdict stable
  key is built from display names, so changing it would silently invalidate
  every stored verdict (section 120.2).
- The CSV ``given_name`` column is deliberately NOT changed: it reports what
  the row states, and the placeholder is what the row states.

INV-05: the fixtures are synthetic.
"""

from __future__ import annotations

from pathlib import Path

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

PLACEHOLDER_GIVENS = ["?", "no entry", "unknown", "none", "n/a", "___"]


def _name_lines(path: Path) -> list[str]:
    """The ``1 NAME`` lines of INDI records only -- the header's SUBM record
    carries one too."""
    lines = []
    in_indi = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("0 "):
            in_indi = line.endswith(" INDI")
            continue
        if in_indi and line.startswith("1 NAME "):
            lines.append(line.strip())
    return lines


def _export(graph: PersonGraph, tmp_path: Path) -> Path:
    out = tmp_path / "out.ged"
    write_gedcom(graph, out)
    return out


class TestUnnamedPerson:
    def test_a_placeholder_given_name_exports_as_surname_only(self, tmp_path):
        g = PersonGraph()
        g.get_or_create_person("?", "Ahornbeck", VARIANTS, 0)
        lines = _name_lines(_export(g, tmp_path))
        assert "1 NAME /Ahornbeck/" in lines
        assert "1 NAME ? /Ahornbeck/" not in lines

    def test_every_placeholder_token_renders_the_same_way(self, tmp_path):
        for i, given in enumerate(PLACEHOLDER_GIVENS):
            g = PersonGraph()
            g.get_or_create_person(given, "Ahornbeck", VARIANTS, 0)
            lines = _name_lines(_export(g, tmp_path / str(i)))
            assert lines == ["1 NAME /Ahornbeck/"], f"{given!r} rendered as {lines}"

    def test_a_placeholder_given_and_no_surname_is_an_empty_name(self, tmp_path):
        """With no surname to fall back on the NAME value is the bare ``//``
        -- no stray space where the given part would have been."""
        g = PersonGraph()
        g.get_or_create_person("?", "", VARIANTS, 0)
        raw = _export(g, tmp_path).read_text(encoding="utf-8").splitlines()
        assert "1 NAME //" in raw
        assert "1 NAME  //" not in raw

    def test_a_real_given_name_is_untouched(self, tmp_path):
        g = PersonGraph()
        g.get_or_create_person("Georg", "Ahornbeck", VARIANTS, 0)
        assert "1 NAME Georg /Ahornbeck/" in _name_lines(_export(g, tmp_path))

    def test_the_person_is_still_exported(self, tmp_path):
        """INV-03: the rendering changes, the person is never dropped."""
        g = PersonGraph()
        g.get_or_create_person("?", "Ahornbeck", VARIANTS, 0)
        text = _export(g, tmp_path).read_text(encoding="utf-8")
        assert text.count("0 @I1@ INDI") == 1

    def test_display_name_is_deliberately_unchanged(self):
        """Changing it would invalidate every stored verdict (120.2)."""
        g = PersonGraph()
        person = g.get_or_create_person("?", "Ahornbeck", VARIANTS, 0)
        assert person.display_name() == "? Ahornbeck"
