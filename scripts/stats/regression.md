# Scientific regression and reproducibility

The verification package retains the native MET statistics, not just the
aggregated plots. Use the STAT comparison utility for a controlled rerun or
a comparison with EVS. It needs only Python 3.8+, not MET or pandas.

## Compare the same cases

```sh
python tests/integration/compare_met_stats.py REFERENCE GENERATED
```

Both inputs can be STAT files or directories. The generated argument can
also be several files or directories. A managed verification experiment
directory selects its **current published** stats, not previous attempts or
unfinished scratch files. To compare two saved attempts explicitly, pass
their individual published generation directories.

The comparator ignores row order and file grouping, but checks all fields
through the STAT LINE_TYPE column as the case identity, and compares the
complete remaining payload as exact tokens. It reports missing cases, extra
cases, changed records and duplicate case keys separately. The duplicate
check deliberately rejects even identical copies of a case. This tool
compares aggregate STAT records, not individual matched-pair (MPR) records;
it does not silently compare unsupported record types in strict mode.

When comparing a requested verification subset against a much larger
operational EVS STAT file, explicitly allow other reference cases:

```sh
python tests/integration/compare_met_stats.py EVS_DAILY.stat MY_STATS --subset
```

This still requires each generated record to match exactly and rejects
duplicate keys among the compared cases. It is **not** evidence that every
requested case exists; use strict comparisons for that purpose. In a
deliberate same-input experiment-label test, `--ignore-model` and
`--ignore-desc` can remove those identity fields. Only use such switches
when that naming difference is expected. There is no implicit numeric
tolerance; different printed precision, MET versions, observations,
thresholds, masks and scientific settings are differences to investigate,
not silently normalize. Exit status 0 means matching records, 1 means a
mismatch, and 2 indicates invalid or unusable inputs.

The previous comparator always performed a subset test; callers wanting
that behavior now need `--subset`.

## Reproduce without changing the checkout

Submit a small, previously successful request again with `--force`. A new
attempt has unique scratch and retains the previous publication. Compare
the old and new `.published/stats/MODEL/CASE/ATTEMPT/stats` directories
after both have completed. Check the actual attempt numbers with
`stats status` and the attempt manifests. Don't run a full retrospective
just to validate a code change.

Scientific jobs preserve a small content-addressed wrapper source snapshot
under the experiment's `jobs/source/` directory. All tasks staged together
share that snapshot. Submitted job scripts execute that copy, not the
checkout that may change while PBS queues the job. Existing queued jobs
created before this feature retain their original behavior. The snapshot
records the wrapper Git SHA (if available) and the actual file hashes,
including uncommitted code. A changed wrapper creates a new snapshot;
source files are read-only and their fingerprints are checked on execution.
Machine setup scripts inside the wrapper are included; external site setup
scripts are recorded and checked by content hash.

Each successful attempt keeps its own `published_manifest.json`, in
addition to the current manifest. Statistics record staged forecast and
observation paths, file sizes and modification times, EVS SHA and required
dependency hashes, declared software versions, and metadata from the
loaded compute environment. Input links are checked before execution;
source metadata, selected EVS dependencies and environment setup are checked
again before publication. Plotting records the STAT input file inventory
and runtime Python package versions. For cached rendering, the aggregated
data, exact source identity, and resolved request remain available.

This is not a full archival or container system. The EVS tree, external
fixed data, installed libraries and input data remain outside the source
snapshot, and size/mtime checks are not cryptographic hashes of large
forecast/observation files. Do not edit live EVS or fixed data during jobs.
Historical transfer jobs still operate on the live checkout. Keep old
source snapshots and published generations until the experiment is no
longer needed. Prepared-observation cache keys use stable wrapper-relative
dependency names, not different snapshot paths; the revised key format
causes a one-time cache miss for previous-format entries.

## What the checks establish

`python -m unittest discover -s tests` includes small, deterministic
scientific fixtures without any site environment. They check exact self
comparison across the eight existing plot types, separately calculated
scalar errors, contingency-table metrics, ROC counts/rates and neighborhood
scores, time-lag and partial-horizon equalization, and threshold handling.
A common forecast-case count is **not** identical to a common observation
population. The retained `MATCHED_PAIRS` counts can differ between models
and observation averages can differ even after case equalization.

Earlier WCOSS2 CCPA, radar, severe and regional raw/prepared comparisons
remain useful regression evidence. Do not require expensive re-runs of all
of those cases after every change. Known inter-model CAPE OBAR and PTYPE
event-count differences require observation-population investigation;
compare snowfall only on matching forecast windows. A one-cycle
experimental comparison verifies workflow behavior, not a model ranking.
