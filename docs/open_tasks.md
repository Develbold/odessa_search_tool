# Open tasks

Findings from the analysis pass that were deliberately left open, with
enough context to pick each up cold. Closed findings are not listed here
-- they are in `git log`.

## 1. Measure the same-name collision rate in columnar registers

**Settle this before writing any register parser.** Single REG-FM
documents contain 23,130 repeated (surname, given) pairs, 20,565 of which
name provably different parents. The parser design leans entirely on the
existing sanity checks plus `identity_suffix` to keep those apart, but
nobody has measured how many slip past every check. The `.odessa_cache/`
corpus is enough to measure it without touching the network.

This is the one unmeasured risk to the data-quality invariant the project
is built around. Everything else in `docs/vital_record_formats.md` is an
engineering trade-off; this is not.

## 2. Decide the Magdalena/Magdalene variant-table trade

`name_variants.json` does not list Magdalena/Magdalene, so they resolve
to different identity keys.

- Leave it alone: a parsed birth register puts `18 Jan 1906` on a new
  duplicate person rather than on the existing `Magdalena Kessler`, so
  the register never corrects the date it was meant to corroborate.
- Add the pair: the date routes correctly, and the same change merges an
  aunt into her niece (both `Kessler`, both a spelling of Magdalena,
  same page of `arc190ba.txt`, different parents).

Neither option is free. See `docs/vital_record_formats.md` section 3f.

## 3. Column splitting for fixed-width tables

`_split_fields` (runs of 2+ spaces) cannot parse the register formats:
identical-looking rows yield 4, 5, 6 or 7 fields, and when father and
mother are blank the film number slides into the father's slot. A hybrid
of header-token offsets snapped to blank-in-every-row gutters worked on
six prototype files -- six files, not a proof. No solved replacement
exists yet.

## 4. Whether to infer a father's surname from the family surname

Register father cells read `Sterbweiderich`, not `Sterbweiderich Kessler`. Nothing
in `extraction.py` invents a surname today, so this would be a new kind
of inference. The two-word case is genuinely undecidable (`Jakob Adam` is
given+surname, `Johann Georg` is two given names) and covers 15.1% of
rows. The proposal is to emit nothing for those, accepting 68.9%
coverage. Whether the inference is acceptable at all is unresolved.

## 5. The parent/child gap check still misses its own target case

`MAX_MOTHER_CHILD_GAP_YEARS = 52` was chosen to catch a skipped
generation, but a grandmother recorded as the mother at the low end of
that range -- a 45-52 year gap, common when both generations married
young -- still passes. Tightening below ~50 would start rejecting genuine
late motherhood, which is well attested in these records. Left as a
partial mitigation. Worth revisiting only if a real case turns up.

## 6. The request budget is still exceeded by up to 42

Documented rather than fixed, by decision. When the budget runs out
mid-person the crawl restarts that person's whole search from the first
category, spending up to `2 * len(ODESSA_CATEGORIES) + max_docs_per_person`
requests past `--max-requests`; `--no-cache` reaches the full 42 every
time.

The fix, if it is ever wanted, is to let `search_all_categories` catch
`RequestBudgetExceeded` and resume in place rather than unwinding and
restarting -- which moves the "finish the current person" policy from
`crawl.py` into `site.py`.
