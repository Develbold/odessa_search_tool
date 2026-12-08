"""Tests for the prose-spouse subject-anchor gate (EXTR-02 follow-up).

Root cause (extraction.py, the ``_context_windows`` prose loop): the prose
spouse patterns (``en_married``, ``en_wife_of``, ``en_husband_of``, and their
German siblings) pair the CRAWL SUBJECT with whatever name follows the phrase,
inside a window that merely MENTIONS the subject anywhere. The fact-vs-proof
audit of the Lydia Freimark closure GEDCOM surfaced two minted couples whose
own quoted sentences never tie the two people together:

* "Fred married Eva Margaretha Emma Tilgner in 1894" -- the sentence's
  subject is Fred (of the source document's own family), not the crawl
  subject it got paired with;
* "first wife of Jakob Johann Gall: Maria Woellhaf" -- the sentence states
  its own couple; the crawl subject was only an incidental mention in the
  same register block.

The guard: a prose spouse candidate is withheld unless the subject's own
name (given or surname, as a stand-alone token) appears within a short
naming window immediately before the matched phrase. A "he/she married"
pronoun whose referent the window never names is unprovable prose and
stays unpaired (the same honest-absence discipline D053 applies to
columnar-classified documents).

The text used here is entirely synthetic: all names are drawn from
``SYNTHETIC_POOL`` (scripts/scan_personal_data.py) and carry no real
personal data.
"""

from odessa_tool.extraction import extract_relatives


_URL = "https://example.invalid/prose_book.txt"

# The subject (Wilhelm Quellenfeld) is mentioned once, in the first
# sentence; the later "married" sentences belong to other people entirely.
# The old pairing folded every later "married" of the paragraph onto the
# subject: Wilhelm x Eva, Wilhelm x Regina, Wilhelm x Josefine.
INCIDENTAL_MENTION = (
    "Wilhelm Quellenfeld was born in Friedenstal in 1874, the son of\n"
    "Georg Quellenfeld and Anna Dornbrunn. The family farmed outside\n"
    "Fred Tannberg's land for some years. Fred married Eva Vennhaus in\n"
    "1894 in Arzis. Gustav Tannberg died young. Ernst Tannberg married\n"
    "Regina Quirlbach in 1899. Otto Tannberg married Josefine Sternfeld\n"
    "in 1902 and left for Leipzig.\n"
)


def test_married_sentences_of_other_people_do_not_pair_with_the_subject():
    result = extract_relatives(INCIDENTAL_MENTION, "Wilhelm", "Quellenfeld", _URL)
    pairs = sorted(
        (c.relation_type, c.raw_name)
        for c in result.relatives
        if c.relation_type == "spouse"
    )
    # the only prose "married" sentences are other people's; nothing pairs
    # the subject with Eva, Regina, or Josefine
    assert not any("Eva" in name or "Regina" in name or "Josefine" in name
                   for _, name in pairs), pairs


def test_a_wife_of_sentence_states_its_own_couple_not_the_subjects():
    # "first wife of <husband>" names the wife BEFORE the phrase and the
    # husband after it; a subject merely mentioned in the surrounding block
    # is neither.
    book = (
        "The register's remarks column reads: first wife of Jakob Tannberg:\n"
        "Maria Quirlbach b. 16 Dec 1874, d. 25 May 1896. Arnold Quellenfeld\n"
        "is noted as a witness alongside Georg Quellenfeld.\n"
    )
    result = extract_relatives(book, "Arnold", "Quellenfeld", _URL)
    pairs = [c.raw_name for c in result.relatives if c.relation_type == "spouse"]
    assert not any("Jakob" in name for name in pairs), pairs


def test_a_named_subject_next_to_the_phrase_still_pairs():
    # The gate is an anchor, not a ban: when the subject's own name sits
    # immediately before the phrase, the pairing is exactly what the
    # sentence states.
    book = (
        "Wilhelm Quellenfeld followed his father onto the family farm, and\n"
        "married Anna Moosbeck in 1890 in Arzis.\n"
    )
    result = extract_relatives(book, "Wilhelm", "Quellenfeld", _URL)
    spouses = [c.raw_name for c in result.relatives if c.relation_type == "spouse"]
    assert any("Anna Moosbeck" in name for name in spouses), spouses
