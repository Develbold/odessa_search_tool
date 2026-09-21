"""Synthetic register documents, one per refusal class that _parse_rows hits.

All names are from SYNTHETIC_POOL (scripts/scan_personal_data.py).
All place names appear in the committed lexicon (name_variants.json).
INV-05 is satisfied: no real names, no real rows.

The first four documents reproduce the classes T03's survey measures. The
last four exercise T04's refusal vocabulary itself (``_refusal_reason``):
the finer codes the survey prints that the first four don't cover, plus a
two-word-ambiguous control proving the INFO non-name log counts only
name-shape refusals, not surname-rule ones.

Column layout used by STRADDLES_DOC and the two format-correct documents:
  col  0-21  Last, First   (22-char field)
  col 22-27  Year          ( 6-char field)
  col 28-39  Place         (12-char field)
  col 40-47  Father        ( 8-char field)
  col 48+    Mother        (remainder)
"""

# ---------------------------------------------------------------------------
# label-straddles-cut
#
# Header token "Father Given" (12 chars) starts at col 40 and ends at col 52.
# The safe data boundary nearest to "Mother" (at col 54) is col 48 (distance 6,
# within _MAX_SNAP=6). _column_cuts places the Mother cut at col 48.
# Straddle check: 40 + 12 = 52 > 48 → straddle → _column_cuts returns None.
# ---------------------------------------------------------------------------
STRADDLES_DOC = (
    "Birth Register Sterbweideenstal (synthetic)\n"
    "\n"
    "Last, First           Year  Place       Father Given  Mother\n"
    "Quellenfeld, Georg    1875  Sterbweideenstal Peter   Dornbrunn, Maria\n"
    "Quellenfeld, Wilhelm  1877  Sterbweideenstal Peter   Dornbrunn, Maria\n"
    "Dornfeld, Jakob       1880  Arzis       Adam    Quellmoor, Eva\n"
    "Ahornbeck, Karl       1882  Sterbweideenstal Georg   Silberaue, Katharina\n"
    "Winteraue, Maria      1885  Arzis       Paul    Ehrenfels, Justine\n"
)

# ---------------------------------------------------------------------------
# roles-incomplete
#
# Header column "Entry" (the name column) contains neither "last" nor "name",
# so _roles never sets roles["name"] and returns None.
# ---------------------------------------------------------------------------
ROLES_INCOMPLETE_DOC = (
    "Arzis Birth Register (synthetic)\n"
    "\n"
    "Entry                         Date   Year Place         Father          Mother\n"
    "Quellenfeld, Georg            20 Oct 1875 Sterbweideenstal   Sterbweiderich       Dornbrunn, Maria\n"
    "Quellenfeld, Wilhelm           7 Mar 1877 Sterbweideenstal   Sterbweiderich       Dornbrunn, Maria\n"
    "Dornfeld, Jakob               28 Dec 1880 Arzis         Adam            Quellmoor, Eva\n"
    "Ahornbeck, Karl                3 Jun 1882 Sterbweideenstal   Georg           Silberaue, Katharina\n"
    "Winteraue, Maria              15 Oct 1885 Arzis         Paul            Ehrenfels, Justine\n"
)

# ---------------------------------------------------------------------------
# non-name-father-cell (year)
#
# Father column holds a 4-digit birth year ("1848") instead of a given name.
# _parse_rows succeeds and returns rows, but _Row.father_name() produces
# "1848 Quellenfeld" -- a fabricated parent with a digit in the name.
# ---------------------------------------------------------------------------
NON_NAME_FATHER_YEAR_DOC = (
    "Sterbweideenstal Birth Records (synthetic)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother\n"
    "Quellenfeld, Georg            20 Oct 1875 Sterbweideenstal   1848            Dornbrunn, Maria\n"
    "Quellenfeld, Wilhelm           7 Mar 1877 Sterbweideenstal   1848            Dornbrunn, Maria\n"
    "Dornfeld, Jakob               28 Dec 1880 Arzis         1855            Quellmoor, Eva\n"
    "Ahornbeck, Karl                3 Jun 1882 Sterbweideenstal   1858            Silberaue, Katharina\n"
    "Winteraue, Maria              15 Oct 1885 Arzis         1851            Ehrenfels, Justine\n"
)

# ---------------------------------------------------------------------------
# non-name-father-cell (place abbreviation)
#
# Father column holds a place abbreviation ("Kbl.") instead of a given name.
# _parse_rows succeeds, but father_name() produces "Kbl. Quellenfeld".
# ---------------------------------------------------------------------------
NON_NAME_FATHER_ABBREV_DOC = (
    "Tarutino Birth Records (synthetic)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother\n"
    "Quellenfeld, Georg            20 Oct 1875 Sterbweideenstal   Kbl.            Dornbrunn, Maria\n"
    "Quellenfeld, Wilhelm           7 Mar 1877 Sterbweideenstal   Kbl.            Dornbrunn, Maria\n"
    "Dornfeld, Jakob               28 Dec 1880 Arzis         Kbl.            Quellmoor, Eva\n"
    "Ahornbeck, Karl                3 Jun 1882 Sterbweideenstal   Kbl.            Silberaue, Katharina\n"
    "Winteraue, Maria              15 Oct 1885 Arzis         Kbl.            Ehrenfels, Justine\n"
)

# ---------------------------------------------------------------------------
# Refusal-vocabulary documents (T04): the finer codes _refusal_reason emits,
# each built on the standard layout so the earlier stages all pass.
# ---------------------------------------------------------------------------

# too-few-header-tokens: a Father+Mother header exists but splits into only
# two tokens, under _column_cuts' minimum of four.
TOO_FEW_HEADER_TOKENS_DOC = (
    "Arzis Birth Register (synthetic)\n"
    "\n"
    "Father          Mother\n"
    "Quellenfeld, Georg            20 Oct 1875 Sterbweideenstal   Sterbweiderich       Dornbrunn, Maria\n"
    "Quellenfeld, Wilhelm           7 Mar 1877 Sterbweideenstal   Sterbweiderich       Dornbrunn, Maria\n"
    "Dornfeld, Jakob               28 Dec 1880 Arzis         Adam            Quellmoor, Eva\n"
    "Ahornbeck, Karl                3 Jun 1882 Sterbweideenstal   Georg           Silberaue, Katharina\n"
    "Winteraue, Maria              15 Oct 1885 Arzis         Paul            Ehrenfels, Justine\n"
)

# too-few-data-rows: a well-formed header, but only two name-shaped data rows
# under _MIN_DATA_ROWS.
TOO_FEW_DATA_ROWS_DOC = (
    "Sterbweideenstal Birth Records (synthetic)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother\n"
    "Quellenfeld, Georg            20 Oct 1875 Sterbweideenstal   Sterbweiderich       Dornbrunn, Maria\n"
    "Quellenfeld, Wilhelm           7 Mar 1877 Sterbweideenstal   Sterbweiderich       Dornbrunn, Maria\n"
)

# combined-father-mother-column: one column header names both parents
# ("Father/Mother"), a different layout that _roles refuses. Built on the
# ROLES_INCOMPLETE layout with the two parent labels merged and the two
# parent cells merged, so every earlier stage (tokens, rows, cuts) passes.
COMBINED_FATHER_MOTHER_DOC = (
    "Arzis Birth Register (synthetic)\n"
    "\n"
    "Entry                         Date   Year Place         Father/Mother\n"
    "Quellenfeld, Georg            20 Oct 1875 Sterbweideenstal   Sterbweiderich, Maria\n"
    "Quellenfeld, Wilhelm           7 Mar 1877 Sterbweideenstal   Sterbweiderich, Maria\n"
    "Dornfeld, Jakob               28 Dec 1880 Arzis         Adam, Eva\n"
    "Ahornbeck, Karl                3 Jun 1882 Sterbweideenstal   Georg, Katharina\n"
    "Winteraue, Maria              15 Oct 1885 Arzis         Paul, Justine\n"
)

# Two-word-ambiguous control (name-shaped, withheld by the surname rule only):
# the Father column holds two given names ("Johann Georg") under children
# surnamed Quellenfeld, so father_name() returns None for ambiguity -- not
# because the cell is a non-name. The INFO non-name log must NOT fire here.
AMBIGUOUS_TWO_WORD_FATHER_DOC = (
    "Sterbweideenstal Birth Records (synthetic)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother\n"
    "Quellenfeld, Georg            20 Oct 1875 Sterbweideenstal   Johann Georg    Dornbrunn, Maria\n"
    "Quellenfeld, Wilhelm           7 Mar 1877 Sterbweideenstal   Johann Georg    Dornbrunn, Maria\n"
    "Dornfeld, Jakob               28 Dec 1880 Arzis         Jakob Adam      Quellmoor, Eva\n"
    "Ahornbeck, Karl                3 Jun 1882 Sterbweideenstal   Georg Karl      Silberaue, Katharina\n"
    "Winteraue, Maria              15 Oct 1885 Arzis         Paul Andreas    Ehrenfels, Justine\n"
)
