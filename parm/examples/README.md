# Example requests

The examples here cover a range of verification and plotting jobs, from
relatively simple requests to comparisons of several experiments with
different input paths and forecast schedules. Start with whichever example
is closest to what you want to do and add or remove settings as needed.
Older request YAMLs are still supported.

## Quick start

From the verif-regional checkout on WCOSS2, after configuring your machine profile:

```bash
python drivers/driver.py stats plan parm/examples/stats/metar.yaml
python drivers/driver.py plot plan parm/examples/plots/minimal_evs.yaml
```

Copy a suitable example to your own experiment directory and edit:

- **name** and **output.root**: choose an unused experiment name for new
  scientific settings. Default examples write under your own STMP space.
- **models, dates, selection**: choose the forecasts, periods and lead hours.
  Dates in the examples are illustrative past test/archive windows; real-time
  users must change them to dates with data on disk.
- **machine.profile**: the examples use `../../machines/wcoss2.yaml` relative
  to their original location. If you move the YAML, set it to the absolute
  path to your checkout's `parm/machines/wcoss2.yaml` or another valid profile.
  Check account, queue, scratch and site paths. Requests may override resources.
- **input / observations / dataset roots**: stats normally use machine-default
  paths for the model and observation sources. Plotting reads existing STATs
  from its specified roots. Replace any `/path/to/...` placeholders.
  Path environment variables such as `${USER}` are expanded; undefined
  variables are an error.

Use `stats plan` / `plot plan` to check the actual data, then `stats submit` /
`plot submit` and `stats status` / `plot status` with your edited YAML. Plans
never submit jobs or query HPSS. The plans help you find missing inputs before submitting jobs. Keep in mind
that the dates in these examples may no longer be available on disk. If you
are running a large experiment, first check how many jobs will be submitted.

## Verification

One verification family per YAML. A grid2obs request may combine METAR and RAOB;
multiple models/cycles/leads generate separate tasks. Defaults select EVS
scientific configurations, not necessarily EVS-prepared data.

| Example | What it demonstrates |
| --- | --- |
| [metar.yaml](stats/metar.yaml) | Minimal RRFS surface-temperature verification |
| [raob.yaml](stats/raob.yaml) | Pressure-level temperature, height, humidity and vector winds |
| [precip_ccpa.yaml](stats/precip_ccpa.yaml) | CONUS, 1/3/24-hour precipitation and categorical/neighborhood statistics |
| [precip_mrms.yaml](stats/precip_mrms.yaml) | Alaska raw MRMS Pass2, explicit input bucket duration; adaptation to HI/PR |
| [snowfall.yaml](stats/snowfall.yaml) | NOHRSC, 6/24-hour accumulations |
| [radar.yaml](stats/radar.yaml) | Prepared MRMS REFC/RETOP; raw fallback and Alaska instructions |
| [severe.yaml](stats/severe.yaml) | Raw forecast SSPF, SPC reports and PPF; forecast-only SSPF preparation option |
| [refs_members.yaml](stats/refs_members.yaml) | Multiple individual REFS members, not ensemble statistics |
| [multi_model.yaml](stats/multi_model.yaml) | RRFS/HRRR, model-specific lead schedule, resource overrides and prepared-observation caching |

## Plotting

If you want to try the code without needing access to any operational data,
start with the [synthetic comparison](plots/demo/README.md). Everything needed
for its STAT input is included, and it runs locally.

No verification jobs are necessary if STAT files already exist. Use
`plot list variables` for the supported fields, and `plot inspect REQUEST.yaml`
to inspect observed metadata, thresholds, levels and interpolation.
All eight plot types are represented below.

| Example | What it demonstrates |
| --- | --- |
| [minimal_evs.yaml](plots/minimal_evs.yaml) | Basic forecast-hour mean RMSE from EVS |
| [native_stats.yaml](plots/native_stats.yaml) | Native verif-regional results, model subsets, cycle-dependent leads and unconditioned dewpoint |
| [experimental_comparison.yaml](plots/experimental_comparison.yaml) | Two custom MODEL identities produced by retro verification, distinct styles |
| [mixed_sources.yaml](plots/mixed_sources.yaml) | EVS, native and custom STATs together, reusable datasets, glob/template discovery, per-plot overrides and optional bootstrap intervals |
| [lagged_diurnal.yaml](plots/lagged_diurnal.yaml) | Valid/init-hour means, time-lagged RAP, vector wind and MSLP |
| [ptype_performance.yaml](plots/ptype_performance.yaml) | Precipitation-type performance diagram, individual member comparison |
| [precip_thresholds.yaml](plots/precip_thresholds.yaml) | CCPA performance diagram and threshold-average curves |
| [snowfall_thresholds.yaml](plots/snowfall_thresholds.yaml) | Snowfall threshold mean, selected ending leads |
| [radar_leads.yaml](plots/radar_leads.yaml) | Radar categorical scores by forecast hour at a fixed neighborhood width |
| [upper_air_profiles.yaml](plots/upper_air_profiles.yaml) | Scalar and vector vertical profiles, explicit levels |
| [timeseries.yaml](plots/timeseries.yaml) | HGT RMSE and paired forecast/observed CAPE time series |
| [severe_roc.yaml](plots/severe_roc.yaml) | Severe ROC from pooled PCT bins, and categorical frequency bias |
| [precip_neighborhood.yaml](plots/precip_neighborhood.yaml) | FSS across 18 neighborhood widths |

For a small end-to-end comparison, run **stats/multi_model.yaml** first,
wait for its tasks to finish, then run **plots/native_stats.yaml**. If you
change the stats output root, request name, model IDs or dates, change the
plotting input root, models and dates accordingly. The native plotting source
reads published STATs only and can warn about unfinished verification tasks.

For more sophisticated comparison of operational and experimental datasets,
adapt **plots/mixed_sources.yaml** to your data. Set `use_name` if the model
identity in the STAT file differs from the YAML key. Set `label` for display.
Thresholds and levels use native MET values; display units are converted by
the renderer. Cases are equalized by default, not individual matched pairs.

### Cached rendering

[render_style.yaml](plots/render_style.yaml) is **not a plot request**.
After completing or aggregating a plot request, you can redraw its cached data
without rereading STATs, using a new output directory:

```bash
python drivers/driver.py plot render /path/to/completed_plot_run \
    --output /path/to/new_figures \
    --style-overrides parm/examples/plots/render_style.yaml
```

## Retros

Retro requests can use a private HPSS input cache on WCOSS2. They are not a
guarantee that any specific archive or member still exists. Always preview first:

```bash
python drivers/driver.py stats fetch parm/examples/retros/archived_verification.yaml --preview
# When ready, submit the transfer by removing --preview.
```

| Example | What it demonstrates |
| --- | --- |
| [fetch_forecasts.yaml](retros/fetch_forecasts.yaml) | Native HRRR pressure and RAP awip32 retrieval without verification |
| [archived_verification.yaml](retros/archived_verification.yaml) | Missing operational REFS forecast and observation inputs; omit forecasts: true for observation-only retrieval |
| [experimental_comparison.yaml](retros/experimental_comparison.yaml) | Custom control/experiment paths and templates, noncontiguous dates, archived observations, resource and scratch options |

After a successful transfer, use `stats plan` and `stats submit` for requests
that include a verification section. The forecast-only YAML is for `stats fetch`
only. Archive opt-in never substitutes operational data for custom experiment
forecasts. Operational regional RRFS files are not guaranteed in HPSS, and
native NA files are not silently substituted for regional products. RAP native
forecast retrieval does not enable RAP stats generation. See the archive guide
for availability, supported layouts, and the raw-data cache restrictions.

The retro experimental comparison is intentionally more complex (96 tasks
before checking input availability). Reduce its dates, variables, or lead/cycle
choices for a small first test. After completion, adapt
[plots/experimental_comparison.yaml](plots/experimental_comparison.yaml) to a
contiguous subset of its dates.

## More configuration help

- [Shared YAML structure and options](../../scripts/stats/configuration.md)
- [Observation sources and regional coverage](../../scripts/stats/data_independence.md)
- [Retro retrieval and HPSS](../../scripts/stats/historical_data.md)
- [Plot settings and science](../../scripts/plots/README.md)
- [Resources, statuses, retry and output layout](../../scripts/stats/job_management.md)
- [Scientific validation and reproducibility](../../scripts/stats/regression.md)

The earlier development/validation requests have been retained in
`tests/fixtures/legacy_requests/`. Those are compatibility fixtures, not
additional user-facing examples or promises of live data availability.
