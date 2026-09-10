# Open tasks

Findings from the analysis pass that were deliberately left open, with
enough context to pick each up cold. Closed findings are not listed here
-- they are in `git log`.

## 1. Koblenz and the registers spell places differently

The two source families have different house styles, and birth place is
an identity discriminator (`_describe_conflict` flags any difference
after normalisation), so the same person splits into two nodes when the
crawl sees both:

    koblenz          Arzis   15,777      Arcis      163
    register/other   Arcis   18,384      Arzis    7,009

`Magdalena Kessler` ends up as two people -- `1 Jan 1906 Neu Arzis`
from the Koblenz sheet and `18 Jan 1906 Neu Arcis` from the birth
register -- so the register still cannot corroborate the Koblenz date,
which was the whole point of parsing it.

A duplicate is the failure mode this project prefers over a wrong merge,
so nothing is corrupt. But cross-source corroboration stays blocked until
places can be matched across spellings. `name_variants.json` has
`surname_groups` and `given_name_groups` and no equivalent for places;
adding `place_groups` mirrors an existing, deliberate mechanism. Deciding
which places to list is the actual work, and it is a judgement call about
real villages, not a code change.

## 2. Only one register format is parsed

`odessa_tool/registers.py` handles REG-FM (separate Father and Mother
columns) and refuses everything else. Still unparsed, per
`docs/vital_record_formats.md`: REG-P (single "Parents" column, 33 docs),
MARR (30), EWZ resettlement index (57), GEDLIST (22), and ~25 one-off
layouts. Of the 57 documents whose header names both a Father and a
Mother, the column splitter refuses 5 outright and a further 9 are
dropped because their father column does not hold names -- those 14 are
the cheapest next increment, since the format is already understood.

## 3. Numbered spouse labels break the whole sheet

`_FAMILY_SHEET_LABEL_RE` matches `wife:` but not `wife 1:` / `wife 2:`,
which the Koblenz sheets use for a remarriage. 2,913 such rows appear in
the cached corpus (1,303 `wife 1`, 1,302 `wife 2`, 112 `wife 3`, plus
`husband 1..3` and `mother 2`).

The cost is not just the skipped row. An unmatched line ends the current
block in `_segment_family_group_sheets`, so the sheet is cut in half and
the children land in a fragment with no husband or wife, which
`_parse_family_group_sheet_block` then discards. This family:

    husband:   Vogt   Andreas    14 Apr 1883 Alt Elft   m. 8 Nov 1909 in Albota
    wife 1:    Farndbrook   Dorothea   12 Jun 1887 Tschemtschelly   d. 1933 in Eichedorf
    wife 2:    Roth      Rosine                                  geb. Sterbgrund
    children:            Oskar       1 Sep 1910   m. Olga Ahlried
                         Else        5 May 1912   m. Gustav Ahlhorst
                         ... 3 more

currently yields one husband, no wife, and no children at all.

Matching the label is trivial; deciding what to do with the result is
not. `_FamilySheet` has a single `wife` slot, and the sheet does not say
which children belong to which marriage. Getting that wrong would invent
parent-child edges rather than merely miss them, so this needs a design
decision before a regex change.

## 4. The parent/child gap check still misses its own target case

`MAX_MOTHER_CHILD_GAP_YEARS = 52` was chosen to catch a skipped
generation, but a grandmother recorded as the mother at the low end of
that range -- a 45-52 year gap, common when both generations married
young -- still passes. Tightening below ~50 would start rejecting genuine
late motherhood, which is well attested in these records. Left as a
partial mitigation. Worth revisiting only if a real case turns up.

## 5. The request budget is still exceeded

Documented rather than fixed, by decision. When the budget runs out
mid-person the crawl restarts that person's whole search from the first
category, spending up to `2 * len(ODESSA_CATEGORIES) + max_docs_per_person`
requests past `--max-requests` -- `2 * <categories searched> +
max_docs_per_person`, so 42 with the default all-16-category search and
12 with a single `--categories`. `--no-cache` reaches the full overshoot
every time.

The fix, if it is ever wanted, is to let `search_all_categories` catch
`RequestBudgetExceeded` and resume in place rather than unwinding and
restarting -- which moves the "finish the current person" policy from
`crawl.py` into `site.py`.
