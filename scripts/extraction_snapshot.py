"""Deterministic serialization of extraction output.

Proving a refactor left extraction behaviour unchanged requires comparing
two runs byte-for-byte -- which means the serialized form can carry
nothing that varies between two runs over the same inputs: no dict
iteration order, no float formatting drift, nothing time- or
path-dependent. ``sort_keys=True`` is the same determinism convention
``http_client._cache_key`` already uses for its cache-key payloads.
Shared by the golden regression test here and the before/after comparison
harness in plan 01-02, so the two never drift into serializing extraction
output two different ways.
"""

from __future__ import annotations

import json
from dataclasses import asdict

from odessa_tool.extraction import extract_relatives


def snapshot_extraction(
    document_text: str, subject_given: str, subject_surname: str, document_url: str
) -> str:
    """Run extraction and return a deterministic, byte-comparable
    serialization of the result.

    ``PersonFact.death_context`` (M045/S01) is an additive optional field:
    omitted from the serialized form while it is None, so every pre-M045
    golden entry keeps its exact bytes (the field carries no behaviour
    until a document states a war death) and the key appears only when a
    remark was actually recognized.
    """
    result = extract_relatives(document_text, subject_given, subject_surname, document_url)
    payload = asdict(result)
    for fact in payload.get("person_facts", []):
        if fact.get("death_context") is None:
            fact.pop("death_context", None)
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)
