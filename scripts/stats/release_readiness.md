# Supported workflows and validation

This is a developer-oriented verification package. The intent is to make it
easy to verify experiments using the same scientific settings as EVS, without
requiring that EVS has already generated the input data or statistics. WCOSS2
is the tested system; the machine profile and environment will need to be
adapted and tested before use on another system.

## What can I run?

| Verification | Supported domains / profiles |
| --- | --- |
| METAR and RAOB | CONUS; RRFS, HRRR, individual REFS members |
| CCPA precipitation | CONUS; RRFS, HRRR, individual REFS members |
| MRMS precipitation | AK, HI and PR for RRFS and individual REFS members; AK for HRRR |
| NOHRSC snowfall | CONUS; RRFS, HRRR, individual REFS members |
| MRMS radar | CONUS REFC and RETOP; AK REFC; supported RRFS, HRRR and individual REFS member products |
| SPC surrogate severe | CONUS; RRFS, HRRR, individual REFS members; optional SSPF-only preparation |

The actual variables, lead hours, products and accumulation windows depend on
the model profile and input files. The [examples](../../parm/examples/README.md)
and `stats list-variables` are good places to start. Custom model names and
forecast paths allow comparisons of experiments using those profiles. A
missing forecast or a missing required observation is not interpreted as zero.

The archive facility retrieves supported operational HRRR, REFS member and
RAP products and several observation datasets. It cannot recover data that
were never archived or have expired. In particular, an RRFS NA archive
product is not a replacement for a regional 3-km product. See
[retro retrieval](historical_data.md) for the exact archive limitations.
RAP statistics generation, ensemble verification, additional machines,
custom verification regions and optional online data retrieval are not part
of the initial developer trial.

Plotting can read operational EVS, published verif-regional or custom MET STAT
files, including RAP and individual member statistics. It supports the eight
plot types described in [the plotting guide](../plots/README.md). Equalization
matches forecast cases; it does not guarantee identical station or gridpoint
populations within each case. Confidence intervals and the optional METcalcpy
adapter have limited validation; use the default native backend for the
established workflows.

## Validation so far

The scientific dependency for these tests is EVS
`9b92ab30fe7df2226cdb26cdeb45dd59a2b2f0d9` (MET 12.0.1, METplus 6.0.0 on
WCOSS2). Representative previous live tests include:

- Raw and prepared RRFS MRMS 3-hour precipitation (AK, HI, PR), radar (CONUS,
  AK) and SPC severe observations: 474 exact STAT records. Raw SSPF, LSR and
  PPF also matched their EVS reference fields at 14,787 valid points.
- Retro retrieval: seven observation files, three forecast products (REFS,
  HRRR, RAP), and reuse of already retrieved files without another transfer.
- Plotting: representative visual checks across all eight plot types. RAP
  CAPE observation-population differences, some PTYPE event-count differences
  against EVS, and a matched-window snowfall comparison remain open scientific
  checks. Visual agreement alone is not proof of exact numerical agreement.
- Experimental comparisons: baseline and GETKF RRFS METAR and RAOB F000
  produced separate model statistics and plotted results. The RAOB F006
  attempts did not have publishable statistics. Forced METAR repeats matched
  104 published records exactly with no missing, extra, changed or duplicate
  records.
- Managed job retries, successful scratch cleanup, output preservation and
  incomplete-source warnings were exercised on WCOSS2. Scientific comparison
  tools and source snapshots are described in [regression.md](regression.md).

These are representative results, not a guarantee of numerical equivalence
for every model, variable or configuration. A plan checks requested settings
and files, not all input payloads.

## Final checks before sharing or changing the code

From a clean checkout (with the correct EVS submodule), run the offline tests
in a Python environment with the dependencies in the main README:

```sh
python -m unittest discover -s tests -v
```

The small [synthetic demo](../../parm/examples/plots/demo/README.md) also
exercises the actual plotting commands and publication without requiring
operational data. It is not a replacement for live MET/METplus tests.

For the WCOSS2 performance repeat, use the saved **pre-efficiency** checkout,
not the most recent develop branch. Use a fresh test directory and the same
STAT archive window for both versions; if retention has removed data, choose
a shorter available window. Also choose a recent RRFS 00Z initialization
with F012 forecasts and METAR observations. For example:

```sh
ROOT="$STMP/vr_release_check_v1"
python tests/integration/efficiency.py prepare \
    "$STMP/vr_efficiency_baseline" "$ROOT" \
    --start 20261116 --end 20261211 --init 20261220 --reverse-plots
# Review preflight and submit only if the inputs are available.
qsub -V "$ROOT/plots.pbs"
qsub -V "$ROOT/stats.pbs"
```

The script writes but does not submit the two jobs. Plotting aggregates the
same inputs with both versions and compares the complete scientific manifest
and plot-ready CSVs. Stats compares the original run with a cold and then a
warm prepared-observation cache; all STAT records must match. It also checks
that the cache was actually generated/reused. The original benchmark ran the
old plot code first; `--reverse-plots` runs the new code first to help identify
filesystem-cache effects.

After both finish:

```sh
for CASE in plots stats; do
    grep -E '^BENCHMARK|^PASS:|^ERROR:|^  .*timings:|^  pb2nc preparation:' \
        "$ROOT/$CASE.log"
done
du -sh "$ROOT"/{before,after,stats,prepared}
```

The prior live PTYPE aggregation took 525.28 s before and 60.18 s after, with
peak RSS of 132268 and 121192 KiB. The large difference in system time means
this is not a controlled estimate of CPU speedup. METAR took 33.56 s before,
27.85 s cold and 22.75 s warm; all 47 STAT records matched. These are earlier
measurements, not a claim about the final checkout. Compare the repeat rather
than requiring a fixed speedup, since shared I/O and input sizes vary. Disk
usage includes prior output layouts and published artifacts, not just the
cost of calculation. Do not retain temporary test data indefinitely.

If there is a material change in performance or scientific output, investigate
that difference before accepting the release. The tests do not need any new
HPSS transfers. A repeated `stats fetch ... --preview` for a previously fetched
request should report zero missing inputs if its cache remains intact.
