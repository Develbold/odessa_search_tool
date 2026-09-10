# Candidate test subjects: notable Bessarabian Germans

Extracted from the "Bedeutende Vertreter der Volksgruppe" section of the German
Wikipedia article [Bessarabiendeutsche](https://de.wikipedia.org/wiki/Bessarabiendeutsche#Bedeutende_Vertreter_der_Volksgruppe),
for use as real-world test inputs to `odessa-tool` (manual/live runs, not the
automated test suite -- see "How to use this list" below).

Per project policy, **living people are excluded**. One entry (Ute Schmidt) was
dropped from the source list on that basis; see the note at the bottom.

| Name | `--given` | `--surname` | Years | Notable as | Notes |
|---|---|---|---|---|---|
| Christian Sterbweiderich Werner | Christian Sterbweiderich | Werner | 1759–1823 | Founder of the Sarata teacher training school | |
| Ignaz Lindl | Ignaz | Lindl | 1774–1845 | Priest, co-founder of Sarata | |
| Alois Schertzinger | Alois | Schertzinger | 1787–1864 | Co-founder of Sarata | |
| Rudolf Faltin | Rudolf | Faltin | 1830–1918 | Protestant pastor in Kischinew | |
| GottSterbweide Sterbdamm | GottSterbweide | Sterbdamm | 1846–1925 | Cattle trader, large landowner, settlement founder | very common surname -- expect noise |
| Gottlieb Sterbdamm | Gottlieb | Sterbdamm | 1853–1916 | Cattle trader, large landowner, settlement founder | very common surname -- expect noise |
| Andreas Widmer | Andreas | Widmer | 1856–1931 | 1st Duma representative (1906) | we already saw an "Andreas Widmer" appear in a live Karl Stumpp run -- likely a namesake collision, not this person |
| Johannes Gerstenberger | Johannes | Gerstenberger | 1862–1930 | Estate owner, 2nd Duma representative (1907) | |
| Daniel Erdmann | Daniel | Erdmann | 1866–1942 | Mayor, Romanian parliamentary representative | |
| Immanuel Wagner | Immanuel | Wagner | 1870–1946 | Mayor, founder of the home museum | "Wagner" is common in the corpus -- expect noise |
| Daniel Haase | Daniel | Haase | 1877–1939 | Senior pastor, Romanian parliamentary representative | |
| Immanuel Winkler | Immanuel | Winkler | 1886–1932 | Pastor, politician for Black Sea Germans | |
| Karl Schmidt | Karl | Schmidt | ca. 1900 (mayoral term) | Mayor of Kischinew | no birth/death years given in the source -- treat as historical but unverified |
| Karl Rüb | Karl | Rüb | 1896–1970 | Founded an aid organization for Bessarabian/Dobrujan Germans | try surname variant "Rueb" (ü transliteration) if "Rüb" gets no hits |
| Karl Stumpp | Karl | Stumpp | 1896–1982 | Historian of German-Russian diaspora communities | **already our canonical test case** (`tests/test_live_integration.py`); confirmed present in the corpus, mostly cited as an author rather than as a genealogical subject |
| Otto Ahlbrook | Otto | Ahlbrook | 1899–1989 | Chairman, German People's Council for Bessarabia | |
| Immanuel Baumann | Immanuel | Baumann | 1900–1974 | Senior Protestant pastor | |
| Christian Fieß | Christian | Fiess | 1910–2001 | Founded the Bessarabian-German home museum | try ASCII "Fiess" first -- we already saw a "Christian FIESS Files Index" as a live hit while investigating a different name, so this person's own collection appears to be indexed on the site |
| Hugo Schreiber | Hugo | Schreiber | 1919–2007 | Jurist, community-newsletter editor | very common surname -- expect noise |
| Edwin Kelm | Edwin | Kelm | 1928–2021 | Chairman, Bessarabian Germans association | |
| Arnulf Baumann | Arnulf | Baumann | 1932–2022 | Pastor, federal chairman of a church aid committee | |
| Viktor Dulger | Viktor | Dulger | 1935–2016 | Engineer, inventor, entrepreneur, arts patron | |
| Heinrich Fink | Heinrich | Fink | 1935–2020 | Theologian, VVN-BdA chairperson | |
| Horst Köhler | Horst | Kohler | 1943–2025 | Former German federal president; child of Bessarabian German parents | already live-tested in this project (see chat history) -- site transliterates "Köhler" as "Kohler" (no umlaut/digraph); his own parents were not found in the corpus |

## How to use this list

These are candidates for **manual, one-off live runs** you trigger yourself, e.g.:

```bash
odessa-tool --given Christian --surname Fiess --contact "you@example.com" \
  --max-tree-search-depth 1 --max-requests 40 --formats gedcom graphml
```

They are deliberately **not** wired into the automated test suite as additional
live tests. `tests/test_live_integration.py` intentionally stays a single,
env-gated, opt-in test (Karl Stumpp) -- multiplying that to run against the
real site for two dozen names every time someone opts in would work against
the project's low-volume, personal-research posture (see the robots.txt
disclosure in the README). Use this list to pick a name for your own manual
verification runs, the way Karl Stumpp and Horst Köhler were used earlier in
this project's development.

## Excluded from the source list

- **Ute Schmidt** (b. 1943, historian) -- no death year given in the source;
  appears to still be living. Excluded per this project's rule to never use
  living people in test cases.
