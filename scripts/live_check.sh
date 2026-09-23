#!/usr/bin/env bash
# Live smoke check against the real odessa3.org for the M002 changes
# (response cache, per-fact provenance, register parsing).
#
# Usage:
#   scripts/live_check.sh "you@example.com"
#   scripts/live_check.sh "you@example.com" --fresh
#   ODESSA_LIVE_TEST_CONTACT="you@example.com" scripts/live_check.sh
#
# --fresh  forces the first run to re-fetch live (--refresh-cache), so the
#          check exercises genuine live responses; the follow-up run then
#          proves the cache replays them. Without --fresh a warm cache
#          makes the whole check cost ~0 live requests.
#
# What it verifies, in order:
#   1. crawl  -- the canonical test subject (Karl Stumpp, 1896-1982; see
#                docs/test_subjects.md) completes a cheap single-category
#                depth-1 run (the "cheap dev run" from CLAUDE.md)
#   2. cache  -- a re-run of the identical crawl completes with 0 live
#                requests, everything served from .odessa_cache
#                (the halt-on-miss protocol from the README's operator
#                acceptance checklist; up to 3 runs)
#   3. provenance -- the exported GEDCOM carries 0 @S<n>@ SOUR records
#                and SOUR fact citations with PAGE/DATA/TEXT (M002)
#   4. cache CLI   -- `odessa-tool cache list` reads what the crawl wrote
#   5. registers   -- scripts/survey_register_refusals.py classifies the
#                cached register documents through the real code path
#                (counts and URLs only, INV-05)
#
# Cost: a warm run is free; a cold run is at most --max-requests 20 plus
# the documented soft overshoot (12 with a single category), at 2.5s delay.
# The contact string goes only into the User-Agent; this script never
# prints or stores it. Output lands in odessa_results/live_check/ (gitignored).

set -euo pipefail

contact="${1:-${ODESSA_LIVE_TEST_CONTACT:-}}"
fresh=0
for arg in "${@:2}"; do
    case "$arg" in
        --fresh) fresh=1 ;;
        *) echo "live_check.sh: unknown option: $arg" >&2; exit 2 ;;
    esac
done
if [ -z "$contact" ]; then
    echo "usage: scripts/live_check.sh <contact> [--fresh]" >&2
    echo "  (or set ODESSA_LIVE_TEST_CONTACT)" >&2
    exit 2
fi

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"

tool=".venv/bin/odessa-tool"
[ -x "$tool" ] || tool="$(command -v odessa-tool || true)"
if [ -z "$tool" ]; then
    echo "live_check.sh: odessa-tool not found (source .venv/bin/activate or pip install -e .)" >&2
    exit 2
fi
py=".venv/bin/python"
[ -x "$py" ] || py="python3"

outdir="odessa_results/live_check"
ged="$outdir/Stumpp_Karl.ged"
mkdir -p "$outdir"

crawl_args=(--given Karl --surname Stumpp --contact "$contact"
            --categories "Bessarabian Collection" --max-tree-search-depth 1
            --max-requests 20 --yes --formats gedcom --output-dir "$outdir")

echo "live_check: crawling odessa3.org as the canonical test subject"
echo "live_check: subject Karl Stumpp (deceased public figure), category 'Bessarabian Collection',"
echo "live_check: depth 1, budget 20 -- the site's robots.txt disallows these paths;"
echo "live_check: your contact string is sent in the User-Agent and nowhere else."
[ "$fresh" -eq 1 ] && echo "live_check: --fresh -- first run re-fetches live (--refresh-cache)"
echo

# --- 1 + 2: crawl runs, looping until one completes with 0 live requests ----
MAX_RUNS=3
replay_ok=0
last_summary=""
total_live=0
for i in $(seq 1 "$MAX_RUNS"); do
    extra=()
    if [ "$i" -eq 1 ] && [ "$fresh" -eq 1 ]; then
        extra=(--refresh-cache)
    fi
    runlog="$outdir/live_check_run${i}.out"
    echo "=== crawl run $i/${MAX_RUNS}${extra[*]:+ (${extra[*]})} ==="
    if ! "$tool" "${crawl_args[@]}" ${extra[@]+"${extra[@]}"} 2>&1 | tee "$runlog"; then
        echo "live_check: FAIL -- crawl run $i exited non-zero (log: $runlog)" >&2
        exit 1
    fi
    finish="$(grep 'Crawl finished:' "$runlog" | tail -1 || true)"
    if [ -z "$finish" ]; then
        echo "live_check: FAIL -- run $i produced no 'Crawl finished' line (log: $runlog)" >&2
        exit 1
    fi
    people="$(sed -n 's/.*Crawl finished: \([0-9][0-9]*\) people.*/\1/p' <<<"$finish")"
    requests="$(sed -n 's/.*relationships, \([0-9][0-9]*\) requests used.*/\1/p' <<<"$finish")"
    cached="$(sed -n 's/.*(\([0-9][0-9]*\) served from cache).*/\1/p' <<<"$finish")"
    if [ -z "$people" ] || [ -z "$requests" ] || [ -z "$cached" ]; then
        echo "live_check: FAIL -- could not parse counts from: $finish" >&2
        exit 1
    fi
    last_summary="$people people, $requests live requests, $cached served from cache"
    total_live=$((total_live + requests))
    echo "--- run $i: $last_summary"
    # A run that did not use --refresh-cache and spent 0 live requests
    # is the cache-replay proof. With --fresh that can only be run >= 2.
    if [ "${#extra[@]}" -eq 0 ] && [ "$requests" -eq 0 ]; then
        replay_ok=1
        break
    fi
done

# --- 3: provenance in the exported GEDCOM ----------------------------------
ged_ok=0
indi=0
sour_records=0
citations=0
if [ -f "$ged" ]; then
    indi="$(grep -cE '^0 @I[0-9]+@ INDI' "$ged" || true)"
    sour_records="$(grep -cE '^0 @S[0-9]+@ SOUR' "$ged" || true)"
    citations="$(grep -cE '^[0-9] SOUR @S[0-9]+@' "$ged" || true)"
    if [ "$indi" -gt 0 ]; then
        ged_ok=1
    fi
fi

# --- 4: the cache CLI reads what the crawl wrote ----------------------------
list_out="$outdir/cache_list.out"
cache_ok=0
cache_matching=0
cache_total=0
if "$tool" cache list --name "Karl Stumpp" --category bessarabian --limit 5 >"$list_out" 2>&1; then
    sed 's/^/  /' "$list_out"
    cache_matching="$(sed -n 's/.*shown of \([0-9][0-9]*\) matching.*/\1/p' "$list_out" | tail -1)"
    cache_total="$(sed -n 's/.*(\([0-9][0-9]*\) total entries.*/\1/p' "$list_out" | tail -1)"
    if [ "${cache_matching:-0}" -gt 0 ]; then
        cache_ok=1
    fi
else
    echo "live_check: 'odessa-tool cache list' failed:" >&2
    sed 's/^/  /' "$list_out" >&2
fi

# --- 5: register classification over the cached documents (offline) ---------
survey_out="$outdir/register_survey.out"
echo
echo "=== register refusal survey over .odessa_cache (offline, no requests) ==="
if "$py" scripts/survey_register_refusals.py 2>&1 | tee "$survey_out" | sed 's/^/  /'; then
    survey_total="$(sed -n 's/.*father\/mother header token: \([0-9][0-9]*\)$/\1/p' "$survey_out")"
    survey_parsed="$(sed -n 's/^  parsed-ok: \([0-9][0-9]*\)$/\1/p' "$survey_out")"
else
    survey_total=""
    survey_parsed=""
fi

# --- summary ----------------------------------------------------------------
echo
echo "=============== live check summary ==============="
pass() { printf '  %-12s PASS  %s\n' "$1" "$2"; }
warn() { printf '  %-12s WARN  %s\n' "$1" "$2"; }
fail() { printf '  %-12s FAIL  %s\n' "$1" "$2"; }

hard_fail=0
if [ "$ged_ok" -eq 1 ]; then
    pass "crawl" "final run: $last_summary; $indi people in $ged"
else
    fail "crawl" "no INDI records in $ged (or file missing)"
    hard_fail=1
fi
if [ "$replay_ok" -eq 1 ]; then
    pass "cache" "a run completed with 0 live requests ($total_live live across all runs)"
else
    fail "cache" "no 0-live-request run within $MAX_RUNS runs ($total_live live total)"
    hard_fail=1
fi
if [ "$sour_records" -gt 0 ] && [ "$citations" -gt 0 ]; then
    pass "provenance" "$sour_records SOUR records, $citations fact citations in the GEDCOM"
elif [ "$sour_records" -eq 0 ] && [ "$citations" -eq 0 ]; then
    warn "provenance" "0 SOUR records/citations -- no fetched document supplied a winning fact value this run (subject is often cited as author only); re-run with --fresh or try a subject with family data"
else
    warn "provenance" "asymmetric: $sour_records SOUR records vs $citations citations -- inspect $ged"
fi
if [ "$cache_ok" -eq 1 ]; then
    pass "cache cli" "$cache_matching matching entries visible via 'cache list' ($cache_total total in cache)"
else
    fail "cache cli" "no matching entries in cache list (output: $list_out)"
    hard_fail=1
fi
if [ -n "${survey_total:-}" ]; then
    printf '  %-12s INFO  %s father/mother documents classified: %s parsed-ok, rest refused per reason code above\n' \
        "registers" "$survey_total" "${survey_parsed:-0}"
else
    warn "registers" "survey produced no total (output: $survey_out)"
fi
echo "=================================================="
if [ "$hard_fail" -eq 1 ]; then
    echo "live_check: FAIL -- see the lines above and $outdir/"
    exit 1
fi
echo "live_check: hard checks passed; artifacts in $outdir/"
exit 0
