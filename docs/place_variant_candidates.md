# Place-spelling variant candidates

For review. Approved groups become `place_groups` in
`odessa_tool/data/name_variants.json` -- the same curated,
no-fuzzy-matching mechanism `surname_groups` and `given_name_groups`
already use. **Nothing here is applied until you approve it.**

See `docs/open_tasks.md` §1 for why this is needed: birth place is an
identity discriminator, so one person splits into two nodes when the
Koblenz sheets and the registers spell her village differently.

## How these were chosen

Edit distance alone cannot do this job. `neu arzis`/`neu arcis` (one
village) and `neu paris`/`neu arcis` (two villages) both score ~0.88. So
each pair is classified by **what** differs, not by how much:

- Each spelling is reduced to a skeleton absorbing the known German
  transcription alternations -- `oe/ae/ue` umlaut spellings, silent `h`
  in `-thal`, `ph`/`f`, `c`/`k`/`z` for one sound, doubled consonants.
- Skeletons equal -> **Tier A**: only the transcription differed.
- One vowel still differs -> **Tier B**: plausible, a judgement call.
- Anything else -> excluded, because that is what two villages look like.

Two hard exclusions on top, whatever the similarity:

- **A differing qualifier** (`Alt`/`Neu`/`Woltstift`/`Klein`/`Ober`/`Unter`).
  `Alt Arcis` and `Neu Arcis` are three characters apart and are
  different villages, both heavily attested -- while `Neu Arcis` and
  `Neu Arzis` are one character apart and are the same village. That
  inversion is what makes this un-automatable.
- **A qualifier on one side only** (`arzis` vs `neu arzis`): the bare
  name may be either village.

The filter is deliberately conservative, so Tier A is a floor rather
than a ceiling. Real equivalences it still refuses include
`hoffnungstal`/`hoffnunsthal` (a dropped `g`) and
`kurudschika`/`kurutschika` (`d`/`t`) -- add them by hand if you want them.

`K` = occurrences in Koblenz sheets, `R` = in registers. **rescued** is
how many records stop being stranded on a duplicate person if the group
is approved.

## Tier A -- transcription only (144 groups, 12,744 records rescued)

Canonical spelling first (the most frequent). Strike out any group you reject.

| rescued | canonical | variants |
|---:|---|---|
| 1,833 | `neu arcis` (K0/R5011) | `neu arzis` (K1094/R739) |
| 1,120 | `gnadental` (K1302/R748) | `gnadenthal` (K0/R1120) |
| 1,088 | `alt arcis` (K1/R1484) | `alt arzis` (K188/R900) |
| 901 | `kloestitz` (K3371/R3186) | `klostitz` (K0/R901) |
| 835 | `lichtental` (K1297/R805) | `lichtenthal` (K0/R835) |
| 729 | `alt posttal` (K3439/R1739) | `alt postal` (K15/R709), `alt posstal` (K4/R1) |
| 719 | `hoffnungstal` (K2403/R1157) | `hoffnungsthal` (K0/R719) |
| 670 | `Sterbweideenstal` (K2977/R1196) | `Sterbweideensthal` (K0/R670) |
| 556 | `josefsdorf` (K529/R34) | `josephsdorf` (K88/R468) |
| 450 | `sofiental` (K329/R0) | `sophiental` (K52/R233), `sophienthal` (K0/R165) |
| 446 | `heimthal` (K0/R1939) | `heimtal` (K9/R437) |
| 329 | `blumental` (K273/R87) | `blumenthal` (K0/R329) |
| 197 | `seimental` (K17/R270) | `seimenthal` (K2/R195) |
| 184 | `glueckstal` (K136/R1126) | `glucksthal` (K0/R142), `gluckstal` (K0/R33), `gluecksthal` (K0/R9) |
| 164 | `jakobstal` (K631/R111) | `jakobsthal` (K0/R76), `jacobstal` (K5/R55), `jacobsthal` (K0/R28) |
| 148 | `posttal` (K1017/R1) | `postthal` (K0/R123), `postal` (K25/R0) |
| 135 | `fuerstenfeld i` (K375/R0) | `fuerstenfeld ii` (K135/R0) |
| 110 | `kassel` (K14/R833) | `cassel` (K0/R110) |
| 98 | `altarcis` (K0/R165) | `altarzis` (K0/R98) |
| 97 | `arzis` (K2861/R169) | `arcis` (K29/R68) |
| 96 | `plotzk` (K997/R810) | `plotz` (K1/R95) |
| 94 | `neu posttal` (K220/R277) | `neu postal` (K4/R90) |
| 93 | `gruntal` (K0/R69) | `grunthal` (K0/R47), `gruenthal` (K0/R46) |
| 87 | `malojaroslawetz ii` (K132/R5) | `malojaroslawetz i` (K87/R0) |
| 76 | `korntal i` (K228/R0) | `korntal ii` (K76/R0) |
| 72 | `schabolat` (K430/R46) | `schabolatt` (K72/R0) |
| 68 | `neuarzis` (K0/R862) | `neuarcis` (K0/R68) |
| 62 | `elisabethpol` (K0/R69) | `elisabetpol` (K0/R62) |
| 55 | `sofiewka` (K199/R0) | `sophiewka` (K11/R44) |
| 48 | `cataloi` (K295/R0) | `kataloi` (K48/R0) |
| 46 | `heimtal parish` (K0/R149) | `heimthal parish` (K0/R46) |
| 44 | `josephine` (K0/R424) | `josefine` (K1/R43) |
| 36 | `pallas` (K60/R0) | `palas` (K36/R0) |
| 34 | `caratai` (K99/R0) | `karatai` (K34/R0) |
| 31 | `kobadin` (K455/R0) | `cobadin` (K31/R0) |
| 30 | `olgental` (K121/R180) | `olgenthal` (K1/R29) |
| 27 | `furstendorf` (K0/R48) | `fuerstendorf` (K0/R27) |
| 27 | `michalin` (K0/R50) | `michaelin` (K0/R27) |
| 26 | `constantinow` (K0/R38) | `konstantinow` (K0/R26) |
| 25 | `johannesthal` (K0/R27) | `johannestal` (K14/R11) |
| 25 | `krasnaja retschka` (K0/R164) | `krassnaja retschka` (K0/R25) |
| 24 | `karolinchen` (K0/R75) | `carolinchen` (K0/R24) |
| 24 | `apolonia` (K0/R53) | `apollonia` (K0/R16), `appolonia` (K0/R8) |
| 24 | `viktorowka` (K0/R46) | `victorowka` (K0/R24) |
| 23 | `nataliendorf` (K0/R165) | `nathaliendorf` (K4/R19) |
| 23 | `brischtsche i` (K0/R48) | `brischtsche ii` (K0/R23) |
| 22 | `akkermann` (K87/R30) | `akkerman` (K1/R13), `ackermann` (K8/R0) |
| 22 | `fere champenoise ii` (K32/R0) | `fere champenoise i` (K21/R1) |
| 21 | `krasna` (K4435/R5) | `krassna` (K21/R0) |
| 20 | `nikolajewka` (K53/R96) | `nicolajewka` (K1/R19) |
| 20 | `elinow` (K0/R97) | `ellinow` (K0/R20) |
| 19 | `catalui` (K68/R0) | `katalui` (K19/R0) |
| 17 | `murawa` (K0/R100) | `muerawa` (K0/R17) |
| 17 | `konigsdorf` (K0/R17) | `koenigsdorf` (K0/R17) |
| 16 | `nikolaipol` (K0/R22) | `nicolaipol` (K0/R16) |
| 16 | `kalinow` (K0/R31) | `kallinow` (K0/R16) |
| 15 | `nikolaewka` (K14/R2) | `nicolaewka` (K5/R10) |
| 15 | `wandawola` (K0/R41) | `wandawolla` (K0/R15) |
| 14 | `wasilowka` (K0/R26) | `wassilowka` (K0/R14) |
| 14 | `neu viktorowka` (K0/R24) | `neu victorowka` (K0/R14) |
| 13 | `schoendorf` (K0/R80) | `schondorf` (K0/R13) |
| 12 | `segensthal` (K0/R52) | `segenstal` (K1/R11) |
| 11 | `annovka` (K16/R0) | `anovka` (K11/R0) |
| 11 | `cogealac` (K1200/R0) | `kogealak` (K8/R0), `kogealac` (K3/R0) |
| 11 | `annapol` (K1/R78) | `anapol` (K0/R7), `annapoll` (K0/R4) |
| 11 | `altposttal` (K0/R142) | `altpostal` (K0/R11) |
| 10 | `nikolajpol` (K0/R12) | `nicolajpol` (K0/R10) |
| 9 | `missowka` (K31/R0) | `misowka` (K9/R0) |
| 9 | `neu josefsdorf` (K30/R0) | `neu josephsdorf` (K9/R0) |
| 9 | `romanow i` (K0/R23) | `romanow ii` (K0/R9) |
| 9 | `kaluka` (K0/R68) | `kaluca` (K0/R9) |
| 9 | `mosajuwka` (K0/R11) | `mossajuwka` (K0/R9) |
| 9 | `neumannufka` (K0/R30) | `neumanufka` (K0/R9) |
| 8 | `peterstal` (K95/R2) | `petersthal` (K0/R8) |
| 8 | `saratzica` (K9/R0) | `saratzika` (K8/R0) |
| 8 | `mariane` (K0/R22) | `marianne` (K1/R7) |
| 8 | `schabalatt` (K0/R112) | `schabalat` (K0/R8) |
| 8 | `marzelinhof` (K0/R75) | `marcelinhof` (K0/R8) |
| 8 | `alt viktorowka` (K0/R14) | `alt victorowka` (K0/R8) |
| 7 | `hannowka` (K63/R0) | `hanowka` (K3/R4) |
| 7 | `schabo` (K483/R6) | `schabbo` (K0/R7) |
| 7 | `sophiefka` (K0/R8) | `sofiefka` (K7/R0) |
| 7 | `neumanowka` (K0/R94) | `neumannowka` (K0/R7) |
| 7 | `wysoki` (K0/R90) | `wysocki` (K0/R7) |
| 7 | `mariendorf i` (K0/R15) | `mariendorf ii` (K0/R7) |
| 7 | `stara hutta` (K0/R15) | `stara huta` (K0/R7) |
| 7 | `marzelindorf` (K0/R11) | `marcelindorf` (K0/R7) |
| 6 | `dennewitz` (K2479/R1761) | `denewitz` (K0/R6) |
| 6 | `raschkani` (K14/R0) | `raeschkani` (K6/R0) |
| 6 | `czernowitz` (K34/R0) | `cernowitz` (K6/R0) |
| 6 | `Sterbweiderichstal` (K5/R2) | `Sterbweiderichsthal` (K0/R6) |
| 6 | `michalowka` (K0/R65) | `michaelowka` (K1/R5) |
| 6 | `niespodsianka ii` (K0/R15) | `niespodsianka iii` (K0/R6) |
| 6 | `franzdorf` (K0/R36) | `frankdorf` (K0/R6) |
| 6 | `bryszcze l` (K0/R14) | `bryszcze ll` (K0/R6) |
| 6 | `victorufka` (K0/R8) | `viktorufka` (K0/R6) |
| 5 | `america` (K12/R0) | `amerika` (K5/R0) |
| 5 | `krim` (K23/R0) | `krimm` (K5/R0) |
| 5 | `marievka` (K25/R0) | `marievca` (K5/R0) |
| 5 | `konstanza` (K171/R0) | `constanza` (K5/R0) |
| 5 | `niezpodzianka i` (K0/R9) | `niezpodzianka iii` (K0/R5) |
| 5 | `franciszowka` (K0/R24) | `franciszkowka` (K0/R5) |
| 5 | `antonijeff` (K0/R8) | `antonijef` (K0/R5) |
| 5 | `josefine grudek` (K0/R10) | `josephine grudek` (K0/R5) |
| 5 | `kathrinowka` (K0/R12) | `cathrinowka` (K0/R5) |
| 4 | `tschemtschelly` (K969/R156) | `tschemtschely` (K3/R1) |
| 4 | `helenental` (K8/R2) | `helenenthal` (K0/R4) |
| 4 | `zuerichtal krimm` (K7/R0) | `zuerichtal krim` (K4/R0) |
| 4 | `strassburg` (K124/R0) | `strasburg` (K4/R0) |
| 4 | `nicolaevka` (K4/R0) | `nikolaevka` (K4/R0) |
| 4 | `grunbach` (K3/R1) | `gruenbach` (K3/R1) |
| 4 | `ekaterinovka` (K4/R0) | `ecaterinovca` (K4/R0) |
| 4 | `hermannstadt` (K29/R0) | `herrmannstadt` (K4/R0) |
| 4 | `tekirghiol` (K88/R0) | `thekirghiol` (K4/R0) |
| 4 | `pommerania` (K0/R10) | `pomerania` (K1/R3) |
| 4 | `Sterbweideenthal` (K0/R245) | `Sterbweideental` (K0/R4) |
| 4 | `barbatschisna` (K0/R15) | `barbathschisna` (K0/R4) |
| 4 | `wizentow` (K0/R4) | `wicentow` (K0/R4) |
| 4 | `josephiene` (K0/R46) | `josephienne` (K0/R4) |
| 3 | `grossliebental` (K187/R1) | `grossliebenthal` (K1/R2) |
| 3 | `freudental` (K56/R2) | `freudenthal` (K0/R3) |
| 3 | `mannsburg` (K1315/R691) | `mansburg` (K3/R0) |
| 3 | `neudorf` (K18/R944) | `neuedorf` (K0/R3) |
| 3 | `principera elena` (K16/R0) | `prinzipera elena` (K3/R0) |
| 3 | `katlebuk` (K7/R0) | `katlebuck` (K3/R0) |
| 3 | `konstantza` (K7/R0) | `constantza` (K3/R0) |
| 3 | `nikolaijewka` (K3/R1) | `nicolaijewka` (K0/R3) |
| 3 | `carali` (K4/R0) | `karali` (K3/R0) |
| 3 | `kalfa` (K5/R0) | `calfa` (K3/R0) |
| 3 | `palas mare` (K5/R0) | `pallas mare` (K3/R0) |
| 3 | `kloestiz` (K1/R128) | `klostiz` (K0/R3) |
| 3 | `grunwald` (K0/R41) | `gruenwald` (K0/R3) |
| 3 | `rozyszcze` (K0/R898) | `rozyscze` (K0/R3) |
| 3 | `elisabethin` (K0/R9) | `elisabetin` (K0/R3) |
| 3 | `wysokie` (K0/R35) | `wysockie` (K0/R3) |
| 3 | `sernik` (K0/R142) | `sernick` (K0/R3) |
| 3 | `josephin` (K0/R39) | `josefin` (K0/R3) |
| 3 | `romanow l` (K0/R9) | `romanow ll` (K0/R3) |
| 3 | `carolinowka` (K0/R5) | `karolinowka` (K0/R3) |
| 3 | `berditschef` (K0/R4) | `berditscheff` (K0/R3) |
| 3 | `elinow bereske` (K0/R5) | `ellinow bereske` (K0/R3) |
| 3 | `karolinow` (K0/R4) | `carolinow` (K0/R3) |
| 3 | `osstrona` (K0/R6) | `ostronna` (K0/R3) |
| 3 | `tschibeni` (K0/R7) | `tschibenni` (K0/R3) |

## Tier B -- one vowel differs (462 pairs, top 40)

Your judgement. `teplitz`/`toeplitz` is almost certainly one village;
`borodino`/`borodina` probably is; others may well not be.

| rescued | a | b |
|---:|---|---|
| 563 | `teplitz` | `toeplitz` |
| 489 | `schabo` | `schaba` |
| 179 | `wittenberg` | `wittenburg` |
| 159 | `scholtoi` | `scholtoia` |
| 112 | `schabolat` | `schabalatt` |
| 98 | `kischinew` | `kischenew` |
| 96 | `antonowka` | `antonuwka` |
| 87 | `helenowka` | `helenuwka` |
| 72 | `schabolatt` | `schabalatt` |
| 68 | `cataloi` | `catalui` |
| 62 | `murawa` | `murawi` |
| 61 | `walwachowka` | `wolwachowka` |
| 60 | `alexandria` | `alexandrie` |
| 57 | `reschkanowka` | `rischkanowka` |
| 55 | `dabrowka` | `dubrowka` |
| 52 | `protowka` | `protuwka` |
| 51 | `wulka` | `wolka` |
| 46 | `dimitrowka` | `demitrowka` |
| 46 | `josephine` | `josephiene` |
| 45 | `mannsburg` | `mannsberg` |
| 43 | `wysoki` | `wysoka` |
| 42 | `slabotka` | `slobotka` |
| 42 | `mariendorf` | `mariandorf` |
| 42 | `johannisdorf` | `johannesdorf` |
| 41 | `fachria` | `fachrie` |
| 41 | `dombrowka` | `dombruwka` |
| 41 | `alexandria` | `alexandri` |
| 41 | `alexandri` | `alexandrie` |
| 40 | `reschkanowka` | `raeschkanowka` |
| 40 | `raeschkanowka` | `rischkanowka` |
| 39 | `josephine` | `josephin` |
| 38 | `faustindorf` | `faustendorf` |
| 37 | `dimitrowka` | `dmitrowka` |
| 37 | `demitrowka` | `dmitrowka` |
| 37 | `jerusalimka` | `jerusalemka` |
| 35 | `wysoki` | `wysokie` |
| 34 | `dombrow` | `dombrowa` |
| 34 | `sernik` | `serniki` |
| 32 | `fedorowka` | `federowka` |
| 31 | `kischinev` | `kischenev` |

## Excluded (2,370) -- a sample, so you can check the filter

| a | b | why |
|---|---|---|
| `borodino` | `neu borodino` | different qualifier (Alt/Neu/Woltstift...) -- different village |
| `borodino` | `horodin` | difference is not a known transcription alternation |
| `hoffnungstal` | `hoffnunsthal` | difference is not a known transcription alternation |
| `hoffnungstal` | `hoffnungstal ch` | one name carries a qualifier the other lacks |
| `mariewka` | `marienowka` | difference is not a known transcription alternation |
| `Sterbweiderichsfeld` | `Sterbweiderichstal` | difference is not a known transcription alternation |
| `josefsdorf` | `neu josefsdorf` | different qualifier (Alt/Neu/Woltstift...) -- different village |
| `josefsdorf` | `josephdorf` | difference is not a known transcription alternation |
| `kurudschika` | `kurutschika` | difference is not a known transcription alternation |
| `paris` | `arzis` | difference is not a known transcription alternation |
| `tarutino` | `neu tarutino` | different qualifier (Alt/Neu/Woltstift...) -- different village |
| `mintschuna` | `minschuna` | difference is not a known transcription alternation |
| `neu nikolajewka` | `nikolajewka` | different qualifier (Alt/Neu/Woltstift...) -- different village |
| `kloestitz` | `kloestiz` | difference is not a known transcription alternation |
| `kloestitz` | `neu kloestitz` | different qualifier (Alt/Neu/Woltstift...) -- different village |
| `caucasus` | `to caucasus` | one name carries a qualifier the other lacks |
| `jakobstal` | `jakobsontal` | difference is not a known transcription alternation |
| `scholtoi` | `scholtoy` | difference is not a known transcription alternation |
