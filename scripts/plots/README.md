# Standalone regional plotting

If you already have MET STAT files, you can plot them without running any
verification jobs through verif-regional. This includes the operational EVS
statistics as well as statistics from one or more experiments. Start with a
request in [parm/examples/plots/](../../parm/examples/plots/), or try the
[self-contained example](../../parm/examples/plots/demo/README.md) first.
When copying a request elsewhere, check relative file and machine paths.
Run `python drivers/driver.py plot --help` for the available commands.

The built-in definitions, labels and styles under `parm/plotting_defaults/`
are used by the plotting code. For most jobs you will not need to edit them;
set your preferences in the request instead.

- `plot list` shows the available topics; `plot --help` explains each command.
- `plot describe severe` provides a concrete surrogate-severe request; `plot describe fhrmean` describes a plot type. `describe` takes a type or family, not a YAML.
- `plot list settings`: quick reference to the configuration keys.
- `plot list variables`: list built-in variable definitions by verification family, observation and MET line type; `list metrics`, `list types`, and `list families` show supported vocabulary.
- `plot resolve REQUEST.yaml`: resolved configuration (including built-in definitions).
- `plot plan REQUEST.yaml`: inexpensive dry run of request settings, output-name conflicts, machine profile (if specified), and file discovery. The final summary separates warnings, errors and submission blockers (incompatible or untracked experiment paths); errors and blockers return a nonzero status without changing existing output. No STAT payloads are read. Not a guarantee of record availability or equalization. Optional before submission; submission also checks request semantics and PBS settings.
- `plot inspect REQUEST.yaml`: native thresholds, display units, field/level pairs, interpolation and counts from up to three files per dataset/family (loads the configured machine environment if MET is not already available). It ignores threshold filters; `--all-files` scans every discovered file. Sampled inventory is not exhaustive. If the request is too restrictive, use `plot inspect REQUEST.yaml --available` to list field/level/observation/interpolation combinations without record filters (the YAML still supplies the model list, family and file-discovery window). This inventory groups thresholds and masks; normal inspection shows actual threshold values.
- `plot run REQUEST.yaml`: process and render locally in a loaded MET/Python environment.
- `plot submit REQUEST.yaml`: submit or resume the PBS job using the configured machine profile and CAM plots environment.
- `plot status REQUEST.yaml`: report tracked execution state and query PBS for active/uncertain attempts.
- `plot aggregate REQUEST.yaml`: produce plot-ready CSVs without figures.
- `plot render OUTPUT_RUN --output NEW_DIRECTORY --style-overrides STYLE.yaml`: redraw cached data;
  optional overrides are restricted to `appearance`, `styles`, and dataset `labels`.

The experiment directory has `plots/` (figures), `plot_data/` (aggregated CSVs),
and `jobs/` (configuration, status, manifest and numbered attempts). A completed
request is skipped by default; confirmed failures are retried using new scratch.
Pass `--force` to deliberately recompute a completed request with unchanged
scientific settings. Legacy results remain readable by `plot render`, but
untracked legacy directories are not automatically adopted. See
[job management](../stats/job_management.md). PBS names include the experiment
name (abbreviated if long).

## Configuration conventions

See [shared verification/plotting configuration](../stats/configuration.md)
and the [examples guide](../../parm/examples/README.md) for minimal through complex requests.
Use `plotting` (legacy alias: `plots`) for the list of plot requests.
All selection keys may be set globally; the optional per-plot
`overrides` mapping accepts `models`, `dates`, `selection`, `processing`
and `appearance`. Model subsets are used for discovery, record pruning,
equalization and rendering; they are not merely legend filters. Mappings
merge recursively, lists/ranges/schedules replace, and null clears inherited
optional selections. Styles can be inherited with `style: rrfs` or
`style: {base: rrfs, linestyle: dashed}`; omit base for automatic palette
selection with custom style properties. Explicitly named styles must exist.


Built-in definitions in `parm/plotting_defaults/` are ports of the pinned EVS
reference definitions. Preset files may override them; request YAML wins.
Use `dataset_definitions` for reusable named datasets, `dataset_defaults` for
shared root/template settings, and `models` (or `datasets`) to select and override them. Use only one of these two equivalent keys. Inline dataset definitions are applied before per-model settings.
Paths are relative to the YAML declaring them. `source` controls file
discovery, not the STAT parser. `evs` (default) follows EVS daily archives;
`verif_regional` follows manifest-owned outputs, with the request-specific root
or optional `verification_request`; `custom` accepts a template or a list
of explicit file paths/globs. Providing files implies custom unless another
source is explicitly chosen. All sources share the same scientific reader.
A model key selects its MODEL by default; `use_name` optionally selects a
different model's records. `label` affects only the legend. Different series
may use the same MODEL with different roots or time shifts. Native discovery
filters by model identity and reads committed STAT manifests only for new runs.
Legacy manifest-owned work directories remain supported with a warning because
their completion cannot be verified. Mixing legacy and managed output for
the same experiment is rejected, as is mixing unrelated request names at a broad root. Explicit files should contain only the requested family's records or
distinguish them unambiguously through metadata.
For initialization-date requests over valid-date archive filenames, the file
search window is calculated from the requested initialization hours and forecast
leads (including plot-specific overrides). If no forecast hours are selected,
the available archive is searched; this can be slower for very large archives.
An optional legacy `valid_search_days` dataset setting can widen the calculated
window or bound searches without selected leads. It is not required.

Selections are in original MET units. The renderer converts display units.
Use `plot inspect` to see exact native threshold strings alongside approximate
converted values. Both MET operator forms (`lt305`, `ge25.4`) and symbolic forms
(`<305`, `>=25.4`) are accepted; quote them in YAML. There is no implicit nearest
threshold or unit guessing. Omit thresholds to select all matching thresholds
within the other selections. For an unconditional continuous score, use
`thresholds: [NA]` and/or `obs_thresholds: [NA]` as appropriate. For example,
dewpoint SL1L2 statistics also contain observation-conditioned populations;
these use an explicit observation threshold in the title and filename.
Different fixed-threshold facets may yield separate figures; threshold means and performance diagrams retain threshold as the x/marker
dimension, with separate figures for mixed threshold operators. Performance-diagram
legend counts represent distinct forecast cases with observed events after
equalization, including one-category-vs-rest PTYPE cases. If models disagree on
the event count, the legend shows the range rather than an invented common count.
For forecast-hour means, each lead is equalized among its participating models.
Sample annotations show counts for the aggregates present at that lead, including
a lead with only one model. Entirely missing leads have no annotation; differing
counts are shown as a range.
Set `appearance.show_sample_sizes: false` to omit counts. The reader prunes unrequested records from the STAT headers before
allocating numeric rows and reports file/record counts as it proceeds.

For a time-lagged dataset, specify `init_shift_hours: -3` (actual initialization
three hours earlier than the nominal comparison cycle). The requested dates,
init hours and forecast leads use the nominal comparison clock; the actual valid
time is unchanged and an earlier cycle has a longer actual forecast lead. The
original STAT lead and actual initialization/lead are retained internally. For
example, at nominal 00Z F012 the -3h dataset uses previous-day 21Z F015. Use a
separate model key with `use_name` pointing at the same MODEL records to plot a
model alongside a lagged version of itself. Lagged labels are automatic (e.g. `RAP (21Z & 09Z)` for nominal 00Z/12Z init-date selection, `RAP-3H` for valid-date selection); an explicit `label` overrides this unless `auto_shift_label: true` is also set. This
is a single fixed offset per dataset, not an automatic multi-cycle selection.

The pipeline keeps different levels, threshold definitions, observation types,
regions, interpolation settings, and coverage thresholds separate; select them
explicitly to limit figure count. For non-lead plots, forecast lead is retained
as a facet unless `forecast_hours` explicitly selects the leads to combine.
For `vhrmean`, `hour_axis` defaults to `valid`; use `init` for initialization-hour
means. `line_type` may explicitly select the source sufficient statistics.

`processing.aggregation` supports `evs` (default), `case_mean`, and `pooled`
(for contingency tables and supported partial-moment types). EVS's mean of
partial moments before computing metrics is **not** a mean of per-case RMSEs.
Neighborhood FSS and PSTD scores use EVS's mean of scores by default. Pooled
aggregation for precomputed derived scores is intentionally rejected rather
than guessed. Counts are exported as forecasts, event-bearing forecasts (where
available), and matched pairs. Equalization is case-level and never silently
turns itself off. It is not matched-pair-level equalization.

`runtime.schema_dir` overrides automatic discovery of installed MET table_files.
The reader chooses the versioned schema from each STAT record. Supported fixed
line types and PCT/PSTD variable-length layouts are explicit; unsupported types
are not silently interpreted as another type. The optional `metric_backend:
metcalcpy` adapter is limited to compatible scalar and CTC metrics; default is
native EVS-compatible formulas until the upstream dependency and numerical
parity have been checked in the target environment.

## Plot options and functional testing

Use `BCRMSE_ME`, `FBAR_OBAR`, `ORATE_FRATE` (alias `BASER_FRATE`), `FBAR_OBAR_SPEED`,
and `FBAR_OBAR_DIR` to request paired curves in one figure. Observation curves
are shared only when their values (and requested confidence intervals) agree
across datasets. For equivalent external STAT metadata, a dataset may supply
`record_aliases`, for example `FCST_LEV: {A06: A6}`; the original values are
retained and conflicting rows are rejected. Accumulation-level zero padding is
normalized automatically. Do not use aliases to combine different physical
quantities or verification grids.

For line plots, optional forecast-case percentile bootstrap intervals use the
requested aggregation estimator. Enable `processing.confidence_intervals.enabled`
with `level` (default 0.95), `repetitions` (5000), `min_samples` (30), and `seed`
(0). Small samples or poorly defined bootstrap distributions have missing
intervals, not zero-width intervals. ROC and performance diagrams do not yet
support interval graphics. Intervals for model differences are not implemented.

For `nbrscale`, `neighborhood_units: km` requires an explicit positive
`grid_spacing_km` on the shared verification grid. Tick labels represent nominal
width (number of gridpoints times spacing), not a radial distance. Input selections
and exported x values remain in gridpoints. The code does not infer grid spacing
from filenames or model resolution.

For precipitation type verified against station reports, select `family: grid2obs`,
`observation: metar`, `variables: [PTYPE]` and optionally `interp_methods: [BILIN]`.
`perfdiag` automatically requests success ratio and probability of detection
with CSI contours, so no metrics setting is needed.
EVS PTYPE multicategory tables (five categories with the 1–4 boundaries) are
converted into one-category-versus-rest contingency tables before aggregation.
The requested category number may be written as `1`, `==1`, or EVS-style `>=1`;
these all mean rain, not a precipitation-type exceedance probability. The four
categories have explicit names on threshold and performance diagrams. Omitting
thresholds selects all four; category names (`rain`, `snow`, `freezing rain`,
`ice pellets`) are also accepted. Nominal category markers are not joined by lines.

The curated [plot examples](../../parm/examples/README.md#plotting) cover all
five families and eight plot types. Original WCOSS2 functional test YAMLs are
preserved under `tests/fixtures/legacy_requests/`.
They use archived STATs only; they do not rerun verification. Actual availability
of their date windows must be checked on WCOSS2. A completed run has a manifest
and plot-ready CSVs as well as figures. Native formulas are still the default;
METcalcpy availability is logged automatically and the optional adapter has not
yet been validated in the target environment. Real-data coverage, EVS visual
parity, and sample/aggregate parity are evaluated in functional testing and
consolidated validation. Reliability, spatial and ensemble graphics remain deferred.

Figure and CSV basenames follow an EVS-inspired convention:
`verif_regional.family.metric.field_level_observation.validYYYYmmdd-YYYYmmdd.vhrHH.fhrHH.plottype.region`.
Regular hour selections include their step when greater than one (`fhr06-24by06`);
irregular selections list each hour. Fixed thresholds and neighborhood widths
are included when applicable. A digest is used only to disambiguate otherwise
identical or unusually long basenames; the full specifications and fingerprints
are retained in the manifest. Set `verification_grid: G211` in a plot request
or shared selection to include a known common grid in the filename. It is a
label, not a regridding instruction, and is not guessed from a model's native
resolution. `output.root` and `name` determine the run directory. Cached
rendering retains the original basenames for compatibility with existing CSVs.

Threshold mean and performance diagrams keep distinct forecast/observation threshold operators in separate figures, even if the thresholds were omitted.

Filenames encode the requested date window and retained date-axis hours together
(e.g. `init00z_20260910-20261209`), the retained forecast leads
(e.g. `fhr03-48by03` for 3-hour increments), and any explicitly selected hours on
the opposite time axis. Full configuration and actual data coverage are in the
manifest. Titles retain three lines: metric/plot, field/domain/validation source,
and date/lead selections. Cached rendering keeps existing artifact names.

### Time-series coverage and axis labels

For a combined forecast/observation plot, use `metrics: [FBAR_OBAR]`;
`metrics: [FBAR, OBAR]` requests separate figures. Paired figures use the
EVS-style solid/dashed metric legend and model color/marker legend. A common
observation curve is drawn only when the model-specific observation values
agree, otherwise the individual curves remain visible.

Time series log requested-slot coverage by dataset before and after forecast
case equalization. Missing slots remain gaps; the log does not infer whether a
missing record was caused by archive availability, production, or earlier
verification filtering. UTC tick labels use hour and month/day; the date range
and year are in the title. Major/minor tick locations and numeric precision are
selected from the plotting range, with physical bounds for known nonnegative
scores and CAPE means. Converted threshold labels follow EVS display rounding;
additional precision distinguishes closely spaced requested thresholds. Native
threshold selection, grouping, scores and CSV contents are unchanged. Use
`FORECAST_COUNT`, `EVENT_COUNT`, and `MATCHED_PAIRS` in the plot-ready CSV to
inspect the distinct counts used for annotation.

### Surrogate-severe categorical scores

For a 5% surrogate-severe frequency bias at neighborhood width 1, use:

```yaml
plotting:
  - type: fhrmean
    family: severe
    observation: lsr
    variables: [SSPF]
    metrics: [FBIAS]
    line_type: NBRCTC
    overrides:
      selection:
        interp_methods: [NBRHD_SQUARE]
        neighborhood_widths: [1]
        thresholds: ['>=0.05']
```

`SSPF` is a readable alias for the EVS STAT field `Prob_MXUPHL25_A24_geHWT`.
The `lsr` observation family uses the LSR-derived PPF for neighborhood scores
(`OBTYPE=PPF`), and LSR for PCT/PSTD. Thresholds are probabilities in native
units (0.05 = 5%), not updraft-helicity thresholds. Use NBRCNT for FSS.
Unknown plot/selection keys are errors during plan and submit, with spelling
suggestions where available. No input files are read by `list` or `describe`.

### Vector wind and accumulation windows

For vector wind, use `UGRD_VGRD` with `observation: raob`, or
`UGRD_VGRD10m` with `observation: metar`. Both use `VL1L2` for
`BCRMSE_ME`; omit `line_type` to infer it, or select `VL1L2` explicitly.
`SL1L2` contains scalar, not vector, partial sums. `BCRMSE_ME` requests
a combined solid/dashed figure; `[BCRMSE, ME]` requests separate figures.
The model time-lag setting is `init_shift_hours` (not `init_hour_shift`).

For contiguous accumulation windows, titles identify both the ending
forecast hours and the covered interval. For example, three 6-hour
accumulations ending at 36, 42, 48 cover forecast hours 30–48. The YAML,
manifest and filename continue to identify ending leads. Single-window,
noncontiguous or overlapping selections retain their normal lead labels.

Vertical profiles display forecast-case counts on the right when sample
equalization is enabled, using the same count/range logic as other line
plots. For exact reproduction of a reference profile, explicitly select
its pressure levels rather than using all available levels.

[severe_roc.yaml](../../parm/examples/plots/severe_roc.yaml) and
[precip_neighborhood.yaml](../../parm/examples/plots/precip_neighborhood.yaml)
provide a pooled-count severe ROC and precipitation FSS neighborhood-scale
example covering all 18 operational CONUS CCPA widths. Both use the November
2026 operational archive. Actual coverage and equalization are checked when
executed. The original seven-model validation requests remain in the fixtures.

For grid2obs `MSLP`, equivalent comparison metadata (`MSLET` and `MSLMA` at Z0, hPa, against ADPSFC `PRMSL`) are grouped under the EVS MSLP definition. These are different model products; their values are not converted or made identical. The original product names are logged. Explicit literal product requests remain distinct.

ROC uses pooled PCT bins (not individual unbinned probabilities); the lowest-bin event and nonevent fractions are logged. POFD is the false alarm rate, not the false alarm ratio FAR. Neighborhood-scale axes label all actual widths when the labels fit. Vertical profiles reserve space for the legend.
