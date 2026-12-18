# Efficiency: first pass

This pass deliberately preserves existing EVS scientific configurations, selected
samples, and score calculations. The changes are serial; adding workers before
measuring per-task memory and configuring PBS resources risks oversubscribing
nodes and increasing shared-filesystem traffic.

## What's different

- Plot ingestion rejects unrelated forecast variables and models before parsing
  complete STAT headers, using the correct MET schema for each file version.
  Filters, aliases and exact header checks remain authoritative. Inspection also
  benefits. Normalize/filter with fewer frame copies, parse repeated metadata only
  once, and equalize cases across models in grouped operations.
- Plot logs report scan, normalization, aggregation/write and rendering times.
- Read common machine/catalog settings once per statistics request and inventory
  each forecast once per field-check batch. Reuse upstream EVS subset processing
  on the selected PrepBUFR rather than searching all observation sources again;
  discard only temporary extracted subset files. Individual METplus calls report
  elapsed CPU/wall time.
- Optionally reuse complete prepared observation products:

      observations:
        prepared_cache: true

  This creates a private cache at `output.root/.prepared-observations`. Instead of
  true, specify an absolute private directory shared by your experiments. Off by
  default pending broader real-data validation. This covers PB2NC, precipitation
  observation accumulation, raw MRMS radar and SPC report preparations, not
  forecasts, statistics, outlook masks, or already prepared EVS observations.
  Inputs, config, settings, runtime and output names constrain reuse. Entries are
  locked, atomically published, checksummed, and copied into the independent run.
  PrepBUFR-derived data may be restricted: the cache must be user-owned and private.
  Keep the cache in an approved storage location. Do not remove active cache entries.
  Reuse is intentionally conservative (for example PB2NC and precip currently
  retain forecast lead in the cache key). No automatic eviction.

## Quick real-data benchmark

Preserve the existing code via a detached worktree before applying the patch.
With both code versions present and the current EVS submodule initialized:

    python tests/integration/efficiency.py prepare BASELINE_WORKTREE NEW_TEST_DIRECTORY

Choose a fresh output directory. Use `--start`, `--end`, `--init`, and
`--stat-root` if the default December 2026 inputs have been scrubbed.
The helper prints two commands for manual PBS submission after staging and
preflight. Both jobs use the same pinned EVS checkout and machine settings.

- Plots: aggregate the same PTYPE request before/after on the same node, compare
  every CSV byte and the aggregation manifest, and report wall time and peak RSS.
- Stats: METAR TMP2m and DPT2m for one RRFS case, compare STAT record multisets before
  and after with cold and warm caches, and check the cache hit/miss records.

A single pair is indicative, not a formal benchmark (the second run may benefit
from filesystem caching). GNU time reports the command and its waited-for children,
not the maximum aggregate RSS of all concurrently active processes; PBS resource
accounting is the authoritative job-level memory measurement. Do not claim exact
scientific agreement if inputs changed between runs. More extensive archive and
family regression cases, parallel task execution, reducing METplus invocations
across compatible variables or widths, and forecast-preparation reuse remain
follow-up work; consider them after measurements and resource configuration.
