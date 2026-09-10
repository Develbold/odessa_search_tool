# Columnar vital records: a format survey and a parser proposal

`odessa_tool` extracts structured facts from exactly one document format:
ODESSA's "Koblenz extraction" family-group sheets, with
`husband:`/`wife:`/`children:`/`father:`/`mother:` row labels, handled by
`_segment_family_group_sheets` / `_parse_family_group_sheet_block` in
`odessa_tool/extraction.py`. Everything else falls through to the prose
regex patterns, which are written for sentences ("son of X", "Sohn des
X") and never match a columnar table row.

This document is a survey of what the other formats actually look like,
measured against the on-disk cache, plus a proposal for what to build
first. **Nothing here is implemented.** It exists so the shape of the
work can be argued about before anyone writes code.

## What was measured

`.odessa_cache/` holds 5,968 JSON files. 5,585 are search-result POSTs
to `/re-cgi-bin/hsearch`; the remaining **382 are fetched documents**
under `/collections/`. Running the current `_segment_family_group_sheets`
+ `_parse_family_group_sheet_block` over all 382:

| | docs |
|---|---|
| yields >= 1 parseable family sheet | 79 (21%) |
| yields 0 parseable family sheets | 303 (79%) |

(An earlier hand count put this at 85 / 297. The difference is the
measure, not the tree: 85 documents contain a block that
`_segment_family_group_sheets` recognises, but 6 of those blocks fail
`_parse_family_group_sheet_block` and yield nothing. 79 is the number
that matters -- documents the crawl actually gets facts out of.)

So roughly four out of five documents the crawl pays a rate-limited,
budget-capped request for are read and discarded.

## 1. Format census

The 303 unparsed documents, grouped by layout. Classification is by
sniffing the document's own column-header line (a line starting at column
0 with three or more runs of two-or-more spaces, containing at least one
of `Film`/`Frame`/`Year`/`Reg`/`Pge`/`Page`/`Remarks`/`Born`/`Birth`/`Death`),
falling back to a couple of content signatures.

| Family | Docs | Data rows | What a row is |
|---|---:|---:|---|
| `PROSE` — no table header found | 61 | 233,845 | mixed bag; see below |
| `EWZ` — resettlement film index | 57 | 178,435 | one person: name, birth date, birth place, film/frame |
| `REG-FM` — register, **separate Father + Mother columns** | 49 | 216,822 | one birth or death, both parents named |
| `REG-P` — register, **single "Parents" column** | 33 | 77,111 | one birth or death, parents in one free-text cell |
| `OTHERH` — one-off header-bearing tables | 31 | 219,092 | ~25 mutually incompatible layouts |
| `MARR` — marriage register | 30 | 27,407 | one marriage: groom, bride, date, place |
| `GEDLIST` — sigil-delimited person list | 22 | 246,716 | one person: birth/death date + place |
| `SPOUSE` — name + spouse column | 9 | 76,257 | one person + one named spouse |
| `Sterbhagen` — village family list (`oo` sigil) | 6 | 20,249 | one couple |
| `CEM` — cemetery listing | 3 | 13,341 | one burial |
| `LAND` — land/plat index | 2 | 16,772 | one land parcel |

**"Data rows" is an upper bound, not a count of records.** It is every
non-blank, non-rule line after the header line, so it includes trailing
prose, section titles and continuation lines. For the two families I
looked at closely the inflation is small (`REG-FM`: 216,822 lines, of
which 216,798 parse as a `Surname, Given` name field). For `PROSE` the
number is close to meaningless.

The `PROSE` bucket is not one format. It is ~15 genuinely prose documents
(obituary indexes, library holdings, narrative family histories) plus a
tail of tables my header sniffer missed because their header does not
start at column 0, is split over two lines, or uses words the sniffer
does not know. Two of the misses are worth naming:

- `stpete/gluc/link/glueckbm.txt`, 21,062 rows, header
  `FATHER (GROOM)   MOTHER (BRIDE)   CHILD (MARRIAGE)   DATE   PLACE   SOURCE`.
  This is the single richest unparsed document in the cache: 18,025 rows
  naming a father, a mother and their child, and 3,036 marriage rows
  flagged by a literal `--- marriage ---` sentinel in the child column.
- `bess/klos/link/klosmarr.txt`, a marriage register where each record is
  **two lines** (groom on line 1, bride indented one space on line 2),
  each with its own father and village columns.

### Do URL path segments predict the format?

Weakly, and not reliably enough to dispatch on. Purity = share of that
directory's documents in its single most common format (`SHEET` = the
already-parsed Koblenz family sheets):

| URL path | Docs | Purity | Formats present |
|---|---:|---:|---|
| `war/ewz` | 55 | 98% | EWZ 54, PROSE 1 |
| `gedcom/list` | 23 | 96% | GEDLIST 22, PROSE 1 |
| `bess/koblenz` | 86 | 91% | SHEET 78, REG-FM 3, OTHERH 3, PROSE 2 |
| `stpete/gros` | 10 | 90% | REG-P 9, MARR 1 |
| `stpete/volhynia` | 11 | 73% | REG-FM 8, MARR 3 |
| `stpete/bess` | 18 | 67% | REG-FM 12, MARR 6 |
| `bess/arcis` | 24 | 58% | REG-FM 14, MARR 10 |
| `churches` | 16 | 56% | PROSE 9, REG-FM 6, OTHERH 1 |
| `stpete/gluc` | 15 | 53% | REG-P 8, MARR 4, PROSE 2, REG-FM 1 |
| `ships` | 14 | 50% | PROSE 7, OTHERH 6, EWZ 1 |
| `war/dai` | 12 | 33% | PROSE 4, OTHERH 3, EWZ 2, MARR 1, SPOUSE 1, SHEET 1 |

Only `war/ewz` and `gedcom/list` are near-pure. Everywhere else the
directory holds births, deaths and marriages side by side, and `bess/koblenz`
mixes the format we already parse with three others. The filename suffix
is a better hint than the directory (`arc186ba`/`arc186da`/`arc193ma`:
`b` = birth, `d` = death, `m` = marriage) but it is a naming convention
of one contributor, not a site-wide rule.

**Conclusion: dispatch on the document's own header line, not on the URL.**
Use the URL only for logging.

## 2. What each family actually gives you

### REG-FM — register with separate Father and Mother columns (49 docs)

Real rows, verbatim, from `bess/arcis/link/arc190ba.txt` (the document
from the motivating defect):

```
Last, First                   Date   Year Place         Father          Mother               Film/It   Pge Remarks

REDACTED, REDACTED           18 Jan 1906 Neu Arcis     Sterbweiderich       Mueller, REDACTED     1766533/1 14
REDACTED, Sterbweiderich           28 Aug 1878 Sterbweideenstahl  Karl            REDACTED, REDACTED 1766533/1 14  W.REDACTED Mueller
Mueller, REDACTED              23 Jun 1879 Neu Arcis     Peter                                1766533/1 14  Wife/Sterbweiderich REDACTED
```

and from `stpete/bess/link/bes187xb.txt`:

```
??, Heinrich                        22 May  1871 Gnadental                                  Siedried, REDACTED                  1884125/2   171  25 No father - Illegitimate
REDACTED, REDACTED                     28 Feb  1874 Brienne        Christian                   REDACTED, REDACTED                    1884125/2   ...
REDACTED, REDACTED                     21 Apr  1878 Brienne        Wilhelm                     REDACTED, REDACTED                    1884125/2   ...
```

Recoverable per row: **subject name** (`Surname, Given`), **birth or death
date** (day+month+year), **place**, **father**, **mother**, **film/page/register
provenance**, and a free-text remarks column.

Measured over all 216,822 rows in the 49 documents:

| | rows | share |
|---|---:|---:|
| name field parses as `Surname, Given` | 216,798 | 99.99% |
| full day+month+year date recovered | 175,414 | 80.9% |
| year only | 3,505 | 1.6% |
| no date | 37,903 | 17.5% |
| father column: **one bare word** (given name, surname implied) | 149,447 | 68.9% |
| father column: two words | 32,749 | 15.1% |
| father column: blank | 19,856 | 9.2% |
| father column: three or more words | 10,468 | 4.8% |
| father column: contains `/` or `,` | 4,218 | 1.9% |
| mother column: `Maidensurname, Given` | 170,801 | 78.8% |
| mother column: blank | 36,781 | 17.0% |
| mother column: anything else | 9,240 | 4.3% |

The record kind (birth vs death vs baptism) is stated in the document's
first line for 45 of 49 documents ("Neu Arcis Birth Records, 1900-1920
(R. Farndkuhle)"). The 4 exceptions are three `Film NN - a Koblenz Extraction`
files and one file that holds a birth section and a death section back to
back.

### MARR — marriage register (30 docs)

`bess/arcis/link/arc193ma.txt`:

```
Groom Last, First     Date   Year Place     Bride Last, First Film/It Pg Reg Remakrs

Woltdamm, Samuel          31 May 1940 Alt Arcis Matt?, Maria      1198694 74 18  Maria from Sarata
Doffinger, Sterbweiderich   7 Oct 1937 Alt Arcis Farndsiek, Emma      1198694 17 60  Frierich from Sterbweideenstal; Emma -Kuschpalat
Farndweide, Sterbweiderich  9 Sep 1937 Alt Arcis Sterbkuhle, Ida       1198694 14 49  widow of Sterbweiderich Rompfer
```

Recoverable: **both spouses' full names**, **marriage date**, **marriage
place**, provenance. No parents, no birth data. This is the cleanest
family in the whole corpus: of 27,407 rows, 27,385 groom fields and
27,251 bride fields parse as `Surname, Given`.

### REG-P — register with a single "Parents" column (33 docs)

`stpete/gluc/link/gluc188b.txt` and `gluc187d.txt`:

```
REDACTED, REDACTED                   18 Oct 1883 Neudorf        Johann REDACTED
REDACTED, REDACTED                    30 Nov 1881 Neudorf        REDACTED/REDACTED REDACTED
REDACTED, Johann (?)                  16 Apr 1885 Klein Neudorf  Sterbweiderich/REDACTED REDACTED
REDACTED, REDACTED               8 May 1878 Woltdammdorf     h: Christian     ... nee REDACTED; widow 40-020
```

One column, at least eight incompatible encodings. Measured over 77,111
rows:

| Parents column shape | rows | share | example |
|---|---:|---:|---|
| two bare words | 17,787 | 23.1% | `Johann Ablass` |
| `Father/Mother Maidenname` | 17,596 | 22.8% | `Sterbweiderich A./REDACTED Sauer` |
| comma form | 14,040 | 18.2% | `Abel, Christian, Klein, Chris` |
| blank | 13,542 | 17.6% | |
| one bare word | 8,549 | 11.1% | `Father-Gottlieb` |
| three bare words | 3,496 | 4.5% | `Johann Jakob Ackermann` |
| four or more words | 2,074 | 2.7% | `Jacob Woltstiftmann  Justina Schm` |
| `h:` / `w:` prefix — **a spouse, not a parent** | 27 | 0.0% | `H: Georg, MN: ?, from Woltstiftliebental` |

Note `Abel, Christian, Klein, Chris` and `Margaretha Schnec` — this column
is narrow enough that names are routinely truncated mid-word at the column
edge.

### EWZ — resettlement film index (57 docs)

`war/ewz/link/ewzms131.txt`:

```
Last, First                    D/M   Year Birth Place                                Film            Frame Remarks

REDACTED, REDACTED            24 Mar 1902 Ossowa, Shitomir                           A3342EWZ50-E062 2578  geb. Falion
REDACTED, REDACTED            15 Aug 1871 Josefstal, Geb. Odessa                     A3342EWZ50-E061 1698  geb. REDACTED, gest. 1916 Josefstal
Farndlohe, Woltriediska                      1884 Karlsruhe                                  A3342EWZ50-E062 1228  geb. Paul, Michael's wife
```

Recoverable: **name**, **birth date**, **birth place**, **maiden name**
(from `geb. X` in remarks — already handled by the existing `de_geb`
pattern), sometimes a death (`gest. 1916 Josefstal`). **No parents, no
spouse.** Consecutive rows sharing a film+frame number are one household,
but that is an inference the source never states, and acting on it would
be exactly the kind of guessing this project avoids.

### GEDLIST — sigil-delimited person list (22 docs)

`gedcom/list/link/klos1.txt`. All 22 documents carry the identical legend
line `* = Born, + = Died, c = Christened, b = Buried`:

```
REDACTED, REDACTED REDACTED           *        1807 * Polen          +        1884 + Sarata
REDACTED, Christian             *  4 Apr 1817 * Kloestitz      + 20 Aug 1817 + Kloestitz
REDACTED, Johann Peter   *  5 Feb 1862 * Hoffnungstal   + 10 Feb 1932 + Hoffnungstal
REDACTED, Gottlieb
```

Recoverable: **name**, **birth date + place**, **death date + place**. The
sigils make this the only family in the corpus that needs no column
geometry at all. **No parents, no spouse, no provenance.** Note the bare
`REDACTED, Gottlieb` rows with no data at all — and there are two of them,
adjacent, in that file.

### The rest

`OTHERH` is ~25 one-off layouts across 31 documents. Three of them
(`bess/koblenz/link/kobbess{1,2,3}.txt`, ~17k rows each) are a
husband/wife index where each record is two lines. Four
(`bess/bessind/link/bipart[1-4].txt`) are a household index keyed by
house number. `churches/link/hoffb.txt` splits the mother across two
columns (`Maiden Name of Mother`, `First Name Mother`) under a two-line
header. `ships/link/mindiv.txt` is the only file in the cache with an
explicit `Sex` column. I would not build for any of these.

## 3. The hard parts

### 3a. `_split_fields` (runs of 2+ spaces) does not work on these tables

This is the single most important finding. These are **fixed-width**
tables, and a column whose content happens to fill it is separated from
the next column by a single space. Splitting `arc183ba.txt` on runs of
2+ spaces gives a different field count for rows of identical layout:

```
'Abermann, Jakob              7 May 1833  Neu Arcis Jakob        Ahlgrund, Justine            1766532/1 8   6'   -> 6 fields
'Arndt, Christian            21 Nov 1858  Neu Arcis Johann       Farndried, REDACTED          1766532/1 101 25'  -> 5 fields
'Hirsch, Jakob               28 Dec 1859  Neu Arcis Johann Georg Brenner, REDACTED             1766532/1 109 37'  -> 4 fields
```

`Neu Arcis` is 9 characters in a 10-wide `Place` column, so `Place` and
`Father` merge. In the third row `Johann Georg` also fills its column, so
`Place`, `Father` and `Mother` all merge into one field. Any parser using
`_split_fields` here silently produces a person called `Neu Arcis Johann`.

Two obvious alternatives, both of which fail on their own:

- **Header token offsets.** The header line's token start positions do
  not equal the data column start positions, because numeric columns are
  right-aligned. In `ewzms131.txt` the `Year` header token starts at
  column 37 but `1902` sits at 36.
- **Data-derived gutters** (columns that are blank in every data row).
  Works perfectly on `gluc188b.txt` and `bes187xb.txt`, and fails on
  `arc183ba.txt`, where every row's `Place` is `Neu Arcis` or `Alt Arcis`
  so the space inside the place name looks like a gutter and the column
  splits into `Neu` | `Arcis`. It also fails on `ewzms131.txt`, where the
  wide free-text `Birth Place` column has no gutter separating it from
  `Film` and `Frame`, so those three collapse into one field.

What does work, on every file I tested, is the **hybrid**: take the
header line's token start offsets as the list of columns, then snap each
one to the nearest blank-in-every-row gutter. I prototyped this in the
scratchpad and it produced correct fields for `arc183ba`, `arc190ba`,
`arc192da`, `bes187xb`, `gluc188b` and `ewzms131`. On `arc183ba` the
snapped cut for the `Date` column lands 3 characters early, splitting
`7 May 1833` into `7` | `May 1833` — harmless in this format only because
the `Date` and `Year` columns have to be re-joined and re-parsed as one
date anyway.

**I would not describe this as solved.** It is a heuristic that happened
to hold on six files. Anyone building this should assert on the recovered
header labels (does the column I think is `Father` actually sit under the
word `Father`?) and skip the document if the assertion fails, rather than
emit misaligned people.

### 3b. Truncation at the column edge

Names are truncated to fit, silently, with no ellipsis:

```
Farndweide, Wilhelm Johann Sterbweideric      (bes187xb.txt, name column 36 wide)
Winkingerode, Hedwig Klara Woltriedisk
Allmendinger, Albert Sterbweideric            (arc190ba.txt)
Heinrich Ackermann/Marg. Schr            (gluc REG-P Parents column)
```

322 of 216,822 `REG-FM` rows (0.15%) have a name within one character of
the column width. That is a floor, not the real rate: `Albert Sterbweideric`
is truncated and is one character short of its column. There is no way to
detect this from the file, and no way to repair it. It Mueller produce
`Sterbweideric Farndweide` as a distinct person from `Sterbweiderich Farndweide`.
Given the project's no-fuzzy-matching rule, that duplicate is the correct
outcome — it just needs to be understood as expected, not as a bug.

### 3c. Blank columns do not shift the row

Good news: because these are fixed-width, a blank column leaves its
columns blank rather than shifting the rest of the row left. Verified on
`arc190ba.txt` (rows with no date and no parents still align) and
`bes187xb.txt` (rows with a mother and no father). This is the one hard
part that turns out not to be hard.

### 3d. Section and header lines interleaved with data

Rare but real. Of all 382 documents, only 2 contain more than one
header-looking line:

- `churches/link/snebgb-d.txt` — a births section and a deaths section in
  one file, with **the same column count and near-identical header text**
  but different semantics (`d/mon Year d/mon Year Father Mother page` vs
  `d/m/y died Father Mother page`). A parser that caches one column
  geometry for the whole document Mueller read the death dates as birth
  dates.
- `cemeteries/sodak/link/bonhomsd.txt` — 10 different headers, one per
  cemetery.

Also: `bess/fiess/link/cf-a-l.txt` has non-record lines mixed straight
into the data (`a notice to the 'marrying'` as a "name"), and every file
has a copyright block and a compiler's note above the header.

### 3e. Sentinels that are not names

`??, ??`, `??, REDACTED Maria`, `?`, `.Ruttke`, `not given, Maria`,
`Ahlhagen, stillborn`, `unMarried` (in the father column of `hoffb.txt`),
`REDACTED, Magdalena nee Oster`, `Deshsien, von, Pauline Emma Ottilie` (two
commas), `Farndkuhle II, Otto II`. The existing `_looks_like_name` catches
some of these and not others — it would reject `Ahlhagen, stillborn`
(lowercase after the split) but accept `not given` as a surname.

### 3f. **How does a parser know a row is about the crawl subject?**

This is the real problem, and it is worse here than in family sheets.

`_matches_subject` works on family sheets because the sheet is a *family*:
matching the subject to the husband, the wife, a child or a grandparent
means the whole surrounding structure is confirmed relevant, and that
confirmation is what licenses emitting every other person on the sheet.
A register row has no family context. It is one line among 17,000, and
the only thing tying it to the subject is that the name matches.

Measured: within a single `REG-FM` document, the same (surname, given)
pair appears more than once in **23,130** cases. In **20,565** of those
the duplicate rows name **different parents**, i.e. they are provably
different people:

```
REDACTED, REDACTED   28 Feb 1874 Brienne  Christian  REDACTED, REDACTED
REDACTED, REDACTED   21 Apr 1878 Brienne  Wilhelm    REDACTED, REDACTED
```

And from the motivating document itself:

```
REDACTED, REDACTED           18 Jan 1906 Neu Arcis     Sterbweiderich       Mueller, REDACTED
REDACTED, Magdalena                       Sterbweideenstahl  Karl            REDACTED, REDACTED
```

Two women, both `REDACTED` + a spelling of `Magdalena`, on the same page,
with different parents — one is the other's aunt.

`name_variants.json` does **not** list Magdalena/REDACTED as variants,
and `person_identity_key` resolves them to different keys
(`given='REDACTED'` vs `given='magdalena'`), so today these stay two
separate people. That is the safe outcome for this pair, but it also
means the register row would not reach the `Magdalena REDACTED` node the
crawl already built from the Koblenz sheets — the corroborating
`18 Jan 1906` would land on a fresh duplicate person instead of
correcting the one with the disputed date, so parsing this format would
not, on its own, resolve the defect that motivated it.

Adding the two spellings to the variant table would route the date to
the right node, and would at the same moment merge the aunt into the
niece. That is the real trade here, and it is worth deciding
deliberately rather than discovering it after a run.

There is no way to pick the right one from the register alone. The only
honest options are (a) emit every matching row and let the existing
sanity checks and `identity_suffix` machinery sort it out, or (b) require
corroboration before emitting anything.

## 4. Design recommendation

### Where it lives

**A new module, `odessa_tool/registers.py`.** Not an extension of
`extraction.py`, for three reasons: `extraction.py` is already 931 lines
and its whole model is "run patterns in a text window near the subject's
name", which is line-local; column geometry is a whole-document property
that has to be derived once and then applied per row; and the
subject-anchoring rule is different enough (see 3f) that mixing it into
the sheet parser would obscure both.

### How it plugs in

It should present exactly the interface `_family_sheet_candidates` already
presents:

```python
def register_facts(
    document_text: str, subject_given: str, subject_surname: str, document_url: str
) -> FamilySheetResult: ...
```

and be called from `extract_relatives` immediately after
`_family_sheet_candidates`, with its `person_facts` fed through the same
merge-by-`(name, identity_suffix)` dict and its `parent_child_facts` /
`marriages` appended to the same lists. `FamilySheetResult`,
`PersonFact`, `ParentChildFact` and `MarriageFact` need no new fields.
**`crawl.py`, `graph.py`, `sanity.py` and the exporters need no changes
at all.** That is the main argument for this shape.

### How a format is detected

Content sniffing only, in this order:

1. Find the document's header line: the first line starting at column 0
   with >= 3 runs of two-or-more spaces, containing one of
   `Film`/`Frame`/`Year`/`Reg`/`Pge`/`Page`/`Remarks`/`Born`/`Birth`/`Death`.
2. Split it into tokens on runs of 2+ spaces. If the tokens contain both
   `Father` and `Mother`, it is `REG-FM`. Otherwise, in the first
   increment, bail out and return an empty result.
3. Derive the record kind (birth / death / baptism) from the document's
   first line, and cross-check it against the header tokens. If they
   disagree, or if the document has more than one header line, bail out.
   That costs 4 of the 49 documents and buys immunity to `snebgb-d.txt`.

The URL is used for the log line and nothing else.

### The smallest useful first increment

**`REG-FM` birth registers only, emitting only facts about rows whose
name matches the crawl subject.**

Why this one:

- It is the format from the motivating defect. `arc190ba.txt` is a
  `REG-FM` birth register, and parsing it supplies exactly the decisive
  third opinion the defect needed: `REDACTED, REDACTED / 18 Jan 1906 /
  Neu Arcis / Sterbweiderich / Mueller, REDACTED`.
- It is the only large family that yields **parent-child edges** (`EWZ`
  and `GEDLIST` yield none; `MARR` yields spouse edges only). 49
  documents, ~217k rows.
- The facts it yields — a birth date and place for the subject — are
  precisely what the existing sanity checks and same-name-collision
  handling need in order to work. It strengthens the machinery that
  guards it.
- It parses cleanly: 99.99% of name fields, 80.9% full dates, 68.9%
  single-token fathers, 78.8% comma-form mothers.

Concretely, the increment emits per matching row:

- one `PersonFact(raw_name, birth_year=<full date>, birth_place=<place>,
  sex=None, is_subject=True)`;
- one `ParentChildFact` for the father, **only if** the father column is a
  single capitalised word (68.9% of rows);
- one `ParentChildFact` for the mother, **only if** the mother column is
  `Surname, Given` (78.8% of rows);
- both `ParentChildFact`s carry `child_birth_year` / `child_birth_place`
  from the row, so `crawl.py`'s existing conflict check fires.

And deliberately emits **nothing** for: rows that do not match the
subject; the remarks column; sex; siblings inferred from shared parents;
spouses inferred from `W. <name>` remarks; multi-word or slashed parent
cells.

`MARR` is the natural second increment and is arguably lower risk than
`REG-FM` (no implied surnames, no parent identity inference, 99.9% clean
on both name columns), but it does not address the defect that started
this and it adds no parent-child edges. `GEDLIST` is the cheapest of all
to parse — sigil-delimited, no column geometry — but it yields only
isolated dated people and would mostly add duplicate nodes. I would do
`MARR` second and `GEDLIST` third, if at all.

## 5. Risks to the project's data-quality invariants

The project's three standing rules are: never fuzzy-match names, never
drop a person, never guess `sex` except from an explicit structured
label. A register parser can violate all three. How, and what the design
above does about it:

### 5a. The implied father surname — the biggest new inference

A `REG-FM` father cell reads `Sterbweiderich`, not `Sterbweiderich REDACTED`. The
surname is implied by the child's. Turning that into a graph node named
`Sterbweiderich REDACTED` is **an inference the source does not make**, and it
is a new kind of inference for this codebase — nothing in `extraction.py`
today invents a surname.

It is usually right and it is sometimes badly wrong:

- **Illegitimate births.** `bes187xb.txt` has `??, Heinrich / 22 May 1871
  / Gnadental / (no father) / Siedried, REDACTED / No father - Illegitimate`.
  Here the child's surname is the mother's. Where the father column is
  blank the rule does not fire, so this case is safe — but a row with a
  father named and the mother's surname on the child is not detectable.
- **The two-word case is undecidable.** `REDACTED, Heinrich ... Jakob REDACTED`
  is Given + Surname. `Hirsch, Jakob ... Johann Georg` is two given
  names. Without a surname dictionary there is no way to tell them apart,
  and 32,749 rows (15.1%) are in this state. The proposal's answer is to
  **not emit anything for them** — accept 68.9% coverage rather than get
  15% of parents wrong. A later refinement could accept the two-word case
  when the second word equals the child's surname.

The mother is the safer side: `Mueller, REDACTED` names her own maiden
surname explicitly, so no inference is needed. But note the consequence —
she enters the graph as `REDACTED Mueller`, while the same woman on her
husband's Koblenz sheet may appear as a `wife:` row also under `Mueller`,
and in a death register as `REDACTED, REDACTED nee Mueller`. The third
spelling Mueller be a separate node. That is the documented
name-variant limitation working as designed, but a register parser Mueller
produce a lot more of it.

**What I would want the owner to decide:** is the implied-surname
inference acceptable at all, and if so should the emitted
`ParentChildFact` carry lower confidence or a distinguishing
`evidence_snippet` so a human in Gramps can see that the father's surname
was inferred rather than read?

### 5b. Same-name collisions with no family context to break the tie

Covered in 3f: 20,565 within-document same-name groups in `REG-FM` that
provably refer to different people. The family-sheet parser handles the
equivalent problem with `_collision_suffix_for`, which works because a
sheet is small and closed — it can compare a child against the handful of
other people on the same sheet. A 17,000-row register has no such bound.

The design's answer is deliberately conservative: **only emit facts for
rows matching the crawl subject's name**, and emit **all** of them, never
picking one. Each emitted `PersonFact` and `ParentChildFact` carries its
own row's birth date, so:

- `crawl.py`'s existing check right after `extract_relatives` sees the
  conflicting birth dates;
- the chronological sanity checks reject implausible parent-child gaps;
- the "3rd distinct parent" structural check rejects the second family's
  parents once the first pair is linked;
- and a rejected relationship still leaves the person in the graph with a
  note, so nothing is dropped.

This is the existing machinery doing its job. It is also the part I am
least confident in: I did not measure how often two same-named register
rows are close enough in date to slip past every check. That measurement
should probably happen before anyone commits to this.

### 5c. Sex

Every `REG-FM` column that could imply sex implies it from a *name*
(`REDACTED` is a woman) or from a *role* (a mother is a woman). The
role case is genuinely structural — the `Mother` column header is an
explicit label, exactly like `wife:` on a family sheet, and the existing
parser does set `sex = "F"` from a `wife:`/`mother:` label. Setting
`sex = "F"` on the mother and `sex = "M"` on the father from a `REG-FM`
row is defensible on the same grounds.

I am still proposing **not to do it in the first increment**, because the
mother/father columns of `REG-P` demonstrably contain husbands (`h: Christian`)
and the `REG-FM`/`REG-P` boundary is decided by a header sniffer I only
tested on six files. If the sniffer misfires, sex gets written from a
column that is not what the parser thinks it is. Sex is cheap to add
later and expensive to un-write from a GEDCOM someone already imported.

### 5d. Failing closed

Every uncertainty in this design resolves to "emit nothing":
unrecognisable header, disagreeing record kind, more than one header
line, multi-word father, non-comma mother, `??` name, a column whose
recovered label does not match what was expected. Silence costs a
document the crawl was already ignoring. A wrong parent-child edge costs
a human an afternoon in Gramps.

## Open questions for the owner

1. Is the implied father surname (5a) acceptable, and at what confidence?
2. Should `REG-FM` or `MARR` be first? `REG-FM` addresses the defect;
   `MARR` is measurably cleaner and has no new inferences.
3. Before building: is it worth measuring how often two same-named
   `REG-FM` rows survive all existing sanity checks (5b)?
