"""Offline tracer for the blood-scoped traversal eligibility contract (M093/S01).

This file reads only tracked artefacts: the design contract under
``docs/blood_scope_design_contract/`` and every module that defines part of
``PersonGraph`` (see ``person_graph_source``). It never
reads ``.gsd/`` or ``.planning/``. Its job is to prove the contract readable
end-to-end: the SPEC's fixed section tree, the pinned vocabularies, the
fixed-order scope-artefact keys, the failure-mode/obligation cross-reference,
and the mutation-path audit re-derived from the live graph source.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from odessa_tool.graph import PersonGraph

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = REPO_ROOT / "docs" / "blood_scope_design_contract" / "01-SPEC.md"
BOUNDARY_PATH = REPO_ROOT / "docs" / "blood_scope_design_contract" / "01-BOUNDARY-DRAFTS.md"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing tracked contract artefact: {path}"
    return path.read_text(encoding="utf-8")


def person_graph_source() -> str:
    """Source text of every odessa_tool module that defines part of
    ``PersonGraph``: the class's own module and each mixin it composes.
    Audits over "the graph source" read this, so a method moving between
    those modules neither hides it from the audit nor needs the audit edited."""
    paths: list[Path] = []
    for cls in PersonGraph.__mro__:
        if cls.__module__.startswith("odessa_tool."):
            path = Path(inspect.getsourcefile(cls))
            if path not in paths:
                paths.append(path)
    return "\n".join(_read(path) for path in paths)


def _spec_section(spec: str, number: int) -> str:
    """Return the body of the level-2 section ``## {number}.``."""
    marker = re.compile(rf"^## {number}\. ", re.MULTILINE)
    match = marker.search(spec)
    assert match is not None, f"SPEC is missing level-2 section {number}"
    following = re.compile(r"^## \d+\. ", re.MULTILINE).search(spec, match.end())
    return spec[match.start(): following.start() if following else len(spec)]


EXPECTED_L2_HEADINGS = [
    "1. Purpose",
    "2. The scope ring",
    "3. Gate mechanics",
    "4. The re-classification ripple",
    "5. D085",
    "6. Byproduct",
    "7. The ambiguity fallback",
    "8. Certificate",
    "9. The out-of-scope recall",
    "10. Ordering and eligibility",
    "11. Invariant preservation",
    "12. Failure-mode register",
    "13. Phase-2 test obligations",
    "14. Contract coverage audit",
]

EXPECTED_L3_HEADINGS = [
    "2.1 Decision table",
    "3.1 Queue API contract",
    "3.2 Crawl-loop integration",
    "3.3 The scope artefact",
    "4.1 A worked ripple",
    "4.2 The failure mode retention prevents",
    "5.1 The memo",
    "5.2 The mutation-path audit",
    "5.3 The deliberate non-bumpers",
    "6.1 The note",
    "6.2 The recording pass",
    "7.1 Trigger class",
    "7.2 The sweep and the cap",
    "7.3 Provenance",
    "8.1 Report fields",
    "8.2 Contract-test assertions",
    "8.3 The producer",
    "9.1 The answer class",
    "11.1 INV-01 -- subject-relative extraction preserved",
    "11.2 INV-02 -- name-only identity matching preserved",
    "11.3 INV-03 -- a failed check rejects the edge, never the person",
    "11.4 INV-04 -- the request budget is deliberately soft",
    "11.5 INV-05 -- no real personal data in tracked files preserved",
    "13.1 Gate mechanics",
    "13.2 Memo, byproducts, fallback",
    "13.3 Certificate and recall",
    "14.1 Decision coverage",
    "14.2 Requirement coverage",
    "14.3 Artifact index",
]

SCOPE_ARTEFACT_KEYS = [
    "gate_scope",
    "blood",
    "affinal",
    "in_law_parents",
    "total",
    "excluded_candidates",
    "byproduct_notes",
    "fallback_searches",
    "fallback_cap",
]

CERTIFICATE_FIELDS = [
    "gate_scope",
    "scope_blood",
    "scope_affinal",
    "scope_in_law_parents",
    "scope_total",
]


def test_spec_has_the_fourteen_level_two_headings_in_fixed_order() -> None:
    spec = _read(SPEC_PATH)
    headings = re.findall(r"^## (.+)$", spec, re.MULTILINE)
    assert headings == EXPECTED_L2_HEADINGS


def test_spec_has_the_twenty_nine_level_three_subsections_in_fixed_order() -> None:
    spec = _read(SPEC_PATH)
    headings = re.findall(r"^### (.+)$", spec, re.MULTILINE)
    assert headings == EXPECTED_L3_HEADINGS
    assert len(headings) == 29


def test_contract_artefacts_carry_no_placeholders() -> None:
    for path in (SPEC_PATH, BOUNDARY_PATH):
        text = _read(path)
        assert "<!--" not in text, f"HTML comment placeholder in {path.name}"
        assert "TODO" not in text, f"TODO marker in {path.name}"
        assert "PLACEHOLDER" not in text, f"PLACEHOLDER marker in {path.name}"


def test_spec_contains_no_fenced_code_block() -> None:
    spec = _read(SPEC_PATH)
    fenced = [line for line in spec.splitlines() if line.startswith("```")]
    assert fenced == []


def test_scope_artefact_keys_are_the_nine_fixed_order_keys() -> None:
    section = _spec_section(_read(SPEC_PATH), 3)
    assert "### 3.3 The scope artefact" in section
    body = section.split("### 3.3 The scope artefact", 1)[1].split("### ", 1)[0]
    listed = re.findall(r"^\d+\. `([a-z_]+)`", body, re.MULTILINE)
    assert listed == SCOPE_ARTEFACT_KEYS


def test_gate_scope_is_three_valued_and_certificate_has_five_fields() -> None:
    spec = _read(SPEC_PATH)
    for value in ("`gated`", "`gated-override`", "`full`"):
        assert value in spec, f"gate_scope value {value} missing from SPEC"
    for field in CERTIFICATE_FIELDS:
        assert f"`{field}`" in spec, f"certificate field {field} missing from SPEC"
    # The five fields are introduced in the section 8.1 report-field table.
    section_8 = _spec_section(spec, 8)
    assert "### 8.1 Report fields" in section_8
    body = section_8.split("### 8.1 Report fields", 1)[1].split("### ", 1)[0]
    rows = re.findall(r"^\| `([a-z_]+)` \|", body, re.MULTILINE)
    assert [row for row in rows if row in CERTIFICATE_FIELDS] == CERTIFICATE_FIELDS


def test_recall_vocabulary_identifiers_are_pinned_in_the_spec() -> None:
    spec = _read(SPEC_PATH)
    for identifier in (
        "STATUS_OUT_OF_SCOPE",
        "REASON_OUT_OF_SCOPE",
        "recall_out_of_scope",
        "REPORT_SCHEMA_VERSION",
    ):
        assert identifier in spec, f"recall identifier {identifier} missing from SPEC"
    section_9 = _spec_section(spec, 9)
    for identifier in (
        "STATUS_OUT_OF_SCOPE",
        "REASON_OUT_OF_SCOPE",
        "recall_out_of_scope",
        "REPORT_SCHEMA_VERSION",
    ):
        assert identifier in section_9, f"{identifier} missing from section 9"


def test_every_failure_mode_test_is_also_a_named_phase_two_obligation() -> None:
    spec = _read(SPEC_PATH)
    section_12 = _spec_section(spec, 12)
    section_13 = _spec_section(spec, 13)
    catching = set(re.findall(r"test_[a-z0-9_]+", section_12))
    assert catching, "section 12 names no catching test"
    missing = sorted(name for name in catching if name not in section_13)
    assert missing == [], f"failure rows without a section 13 obligation: {missing}"


def _mutation_sites(graph_source: str) -> tuple[dict[str, dict[str, int]], set[str]]:
    """Map counter -> method -> increment count, re-derived from the
    ``PersonGraph`` source the caller passes in."""
    sites: dict[str, dict[str, int]] = {"identity": {}, "topology": {}}
    current_method: str | None = None
    for line in graph_source.splitlines():
        def_match = re.match(r"(\s*)(?:async\s+)?def\s+(\w+)", line)
        if def_match and len(def_match.group(1)) <= 4:
            current_method = def_match.group(2)
        if "_identity_version += 1" in line:
            counter = "identity"
        elif "_topology_version += 1" in line:
            counter = "topology"
        else:
            continue
        assert current_method is not None, "increment found outside any method"
        sites[counter][current_method] = sites[counter].get(current_method, 0) + 1
    methods = set(sites["identity"]) | set(sites["topology"])
    return sites, methods


def test_mutation_path_audit_matches_the_live_graph_source() -> None:
    spec = _read(SPEC_PATH)
    section_52 = _spec_section(spec, 5).split("### 5.2 The mutation-path audit", 1)
    assert len(section_52) == 2, "SPEC is missing section 5.2"
    body = section_52[1].split("### 5.3", 1)[0]

    sites, methods = _mutation_sites(person_graph_source())
    identity_sites = sum(sites["identity"].values())
    topology_sites = sum(sites["topology"].values())
    total_sites = identity_sites + topology_sites

    # The contract's stated totals are the live totals.
    assert identity_sites == 5
    assert topology_sites == 13
    assert total_sites == 18
    assert len(methods) == 13
    assert f"{total_sites} increment sites across 13" in body
    assert "5 identity sites and 13 topology sites" in body

    # Every live bumping method is named by the audit table, and vice versa.
    table_rows = [
        line
        for line in body.splitlines()
        if line.startswith("| ") and re.search(r"`\w+`", line)
    ]
    table_methods: list[str] = []
    for row in table_rows:
        columns = [column.strip() for column in row.strip("|").split("|")]
        if columns[0] in ("counter", "---"):
            continue
        table_methods.extend(re.findall(r"`(\w+)`", columns[1]))
    assert set(table_methods) == methods
    assert len(table_methods) == len(set(table_methods)) == 13


def test_boundary_drafts_have_the_six_sections_and_pinned_phrases() -> None:
    drafts = _read(BOUNDARY_PATH)
    headings = re.findall(r"^## (.+)$", drafts, re.MULTILINE)
    assert len(headings) == 6, f"expected 6 boundary sections, found {headings}"
    for phrase in (
        "--no-blood-eligibility-gate",
        "third bound",
        "2x10^5",
        "scope_in_law_parents",
        "ancestors recovered",
        "replay_report.json",
        "counts only",
        "personal-data scanner",
    ):
        assert phrase in drafts, f"boundary drafts missing required phrase: {phrase}"
