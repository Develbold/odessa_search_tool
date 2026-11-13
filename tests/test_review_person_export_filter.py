"""Tests for the People-tab export-type filter (M052 S06 T02).

The shell is one embedded HTML string, so the UI surface is pinned at the
source: the labelled single-select, its canonical option list, the filter
predicate over ``p.export_types``, and the change listener that re-renders
the list without fetching anything.  The predicate itself is mirrored in
Python below so the membership rule is exercised over sample entries --
including a pre-S06 index entry with no ``export_types`` at all, which must
read as "no types" rather than crash or match a specific type.

Synthetic fixture names only (INV-05); every test is offline.
"""

from __future__ import annotations

import re

from odessa_tool import review_explorer

EXPORT_TYPE_ORDER = [
    "full",
    "linked",
    "blood-relatives",
    "blood-spouse-parents",
    "blood-spouse-parents-closure",
    "kinship",
]


def _render_people_body() -> str:
    """The renderPeople function body, up to the next named function."""
    shell = review_explorer._SHELL_HTML
    start = shell.index("function renderPeople() {")
    return shell[start:shell.index("function clearPerson() {")]


def test_people_pane_has_labelled_export_type_select():
    """The People pane carries the labelled single-select, so the filter
    is discoverable and its purpose is named in text (not just a title)."""
    shell = review_explorer._SHELL_HTML
    assert '<label for="export-type-filter">filter by export type</label>' in shell
    assert '<select id="export-type-filter">' in shell
    assert "</select>" in shell


def test_export_type_options_are_complete_and_in_canonical_order():
    """All plus the six export types, in the exporter's canonical order
    (full first) -- the select must not invent or reorder a type."""
    shell = review_explorer._SHELL_HTML
    select = re.search(
        r'<select id="export-type-filter">(.*?)</select>', shell, re.DOTALL
    )
    assert select is not None, "the export-type select must be in the shell"
    body = select.group(1)
    labels = re.findall(r"<option[^>]*>([^<]*)</option>", body)
    assert labels == ["All", *EXPORT_TYPE_ORDER]
    values = re.findall(r'<option value="([^"]*)"', body)
    assert values == ["", *EXPORT_TYPE_ORDER]


def test_render_people_filters_on_export_types_array():
    """renderPeople reads the selected value and keeps only people whose
    stamped ``export_types`` array contains it; null/missing reads as an
    empty list through the ``|| []`` guard, so an old index never throws."""
    body = _render_people_body()
    assert 'document.getElementById("export-type-filter").value' in body
    assert "(p.export_types || []).indexOf(wantedType) !== -1" in body
    assert "if (wantedType)" in body, "an All/unset value must skip the type filter"


def test_export_type_select_change_re_renders_without_a_fetch():
    """A change on the select calls renderPeople; the filter is client-side
    over the already-loaded list, so renderPeople makes no getJSON call."""
    shell = review_explorer._SHELL_HTML
    listener = shell.index(
        'document.getElementById("export-type-filter");'
    )
    zone = shell[listener: listener + 300]
    assert 'addEventListener("change"' in zone, "the select needs a change listener"
    assert "renderPeople();" in zone, "the change listener must re-render the list"
    body = _render_people_body()
    assert "getJSON" not in body, (
        "renderPeople must stay a pure in-memory filter -- no new fetch"
    )


def test_name_filter_and_linked_gedcom_badge_are_preserved():
    """S06 adds a second filter; the name-token filter (every token must
    appear, casefold-contained, any order) and the strictly-true 'ged'
    linked badge keep working unchanged."""
    body = _render_people_body()
    assert "wanted.every(" in body
    assert "hay.indexOf(t) !== -1" in body
    assert "if (p.linked_gedcom === true)" in body
    assert '"ged"' in body


# -- the predicate, mirrored in Python ----------------------------------


def _mirror_render_people(entries: list[dict], query: str, export_type: str) -> list[str]:
    """Mirror of the JS filter predicate, returning the shown ids.

    Kept deliberately literal: name tokens first (every token contained
    in the lowercased display name), then the export-type membership test
    only when a specific type is selected.
    """
    wanted = [token for token in query.lower().split() if token]
    shown = []
    for p in entries:
        hay = (p.get("name") or "").lower()
        if not all(token in hay for token in wanted):
            continue
        if export_type:
            if export_type not in (p.get("export_types") or []):
                continue
        shown.append(p["id"])
    return shown


SAMPLE_PEOPLE = [
    {"id": "P1", "name": "Wilhelm Gruneberg",
     "export_types": ["full", "linked", "blood-relatives", "kinship"]},
    {"id": "P2", "name": "Elisabeth Brauer",
     "export_types": ["full", "blood-spouse-parents"]},
    # A disconnected person is still in the full export (everyone is), but
    # belongs to no blood/kinship scope.
    {"id": "P3", "name": "Otto Krause", "export_types": ["full"]},
    # A pre-S06 index entry carries no field at all.
    {"id": "P4", "name": "Anna Krause"},
    # Explicit null is the other honest pre-S06 shape.
    {"id": "P5", "name": "Wilhelm Krause", "export_types": None},
]


def test_specific_type_selects_exactly_that_membership():
    assert _mirror_render_people(SAMPLE_PEOPLE, "", "blood-relatives") == ["P1"]
    assert _mirror_render_people(SAMPLE_PEOPLE, "", "blood-spouse-parents") == ["P2"]
    assert _mirror_render_people(SAMPLE_PEOPLE, "", "kinship") == ["P1"]


def test_person_in_two_types_appears_under_each():
    assert "P1" in _mirror_render_people(SAMPLE_PEOPLE, "", "blood-relatives")
    assert "P1" in _mirror_render_people(SAMPLE_PEOPLE, "", "kinship")


def test_full_type_shows_every_stamped_person_but_not_old_entries():
    """A specific selection (even 'full') never fabricates membership:
    an index entry without export_types is excluded, not assumed full."""
    assert _mirror_render_people(SAMPLE_PEOPLE, "", "full") == ["P1", "P2", "P3"]


def test_all_shows_old_index_entries_too():
    """All is the no-type branch: pre-S06 entries (missing or null) still
    appear, so an old index is fully browsable."""
    assert _mirror_render_people(SAMPLE_PEOPLE, "", "") == ["P1", "P2", "P3", "P4", "P5"]


def test_export_type_filter_composes_with_the_name_filter():
    assert _mirror_render_people(SAMPLE_PEOPLE, "krause", "full") == ["P3"]
    assert _mirror_render_people(SAMPLE_PEOPLE, "wilhelm", "kinship") == ["P1"]
    assert _mirror_render_people(SAMPLE_PEOPLE, "wilhelm", "blood-relatives") == ["P1"]
    assert _mirror_render_people(SAMPLE_PEOPLE, "elisabeth", "kinship") == []
