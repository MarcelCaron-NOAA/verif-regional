# Verification and plotting request configuration

Verification and plotting share much of the same YAML structure, so you
should not have to learn a separate set of settings for each. Run the commands
from the repository root:
`python drivers/driver.py stats plan REQUEST.yaml` and
`python drivers/driver.py plot plan REQUEST.yaml`. The original unprefixed
verification commands still work. Use `stats list-settings`, `stats
list-variables --model rrfs --obs metar`, `plot list settings`,
`plot list variables` and `plot inspect REQUEST.yaml` for help.

Start with [stats/metar.yaml](../../parm/examples/stats/metar.yaml) and
[plots/minimal_evs.yaml](../../parm/examples/plots/minimal_evs.yaml). See the
[examples guide](../../parm/examples/README.md) for custom forecast and STAT
file layouts, shared and model-specific settings, raw observations and retro
retrieval. Placeholder paths are illustrative.
Review dates and file availability on your machine before submitting.

## Naming and common sections

| Key | Verification | Plotting |
| --- | --- | --- |
| `name` | Name of the verification request | Name of the plotting request |
| `models` | Model names that will be written into the statistics | Model names whose statistics will be plotted |
| `dates` | Date(s), by initialization or valid date | Contiguous date range, by initialization or valid date |
| `selection` | Domain, initialization hours, valid hours, forecast hours | The same time selection plus region, variable levels, thresholds, interpolation and related filters |
| `verification` / `plotting` | Which verification to perform | Which figures to make |
| `output.root` | Parent directory for outputs | Parent directory for outputs |
| `machine.profile` | Machine YAML | Machine YAML for submission (optional for local plotting) |
| `resources` | Per-task PBS overrides | Overrides for the plotting job |
| `scratch` | Temporary root and cleanup behavior | Same |

The model key is the model identity, not the verification method. In
verification only, `verification_profile` selects the EVS forecast file and
scientific configuration. Operational IDs `rrfs`, `hrrr`, and
`rrfsmem1` through `rrfsmem9` infer the profile/member. A custom model ID
needs its profile and an explicit input root. RAP is currently supported for
native forecast retrieval, not statistics generation. Use case-insensitively
distinct model names consisting of letters, numbers and underscores, starting
with a letter, for verification. For plotting, `use_name: rap` under a key
`rap_lagged` reads RAP records without changing the identity of that plotted
series. `label` changes only its legend label. See [plotting](../plots/README.md).

New executions (including legacy request syntax) write published STAT files to
`output.root/name/stats/model/case/` and optional final products to
`output.root/name/products/model/case/`. Tracking information belongs under
`jobs/`. A plot of native statistics uses `source: verif_regional` and
`root: output.root/name`. Plotting output uses `plots/` and `plot_data/`
within its own experiment directory. Existing old-format results remain
readable; they are not automatically adopted for restart. See
[job management](job_management.md) for the layout, resources and retry rules.

## Time selections

An inclusive range is {start: 0, end: 48, step: 3}; step defaults to 1.
Lists can also contain ranges. For verification, `dates.days` accepts a list
of individual dates or inclusive day ranges, optionally specifying a day step.
For plotting, continue to use start/end; noncontiguous dates are deferred.
If omitted, dates.by defaults to init for verification and valid for plotting
(the historical plotting default). Explicit is recommended.

```yaml
dates:
  by: valid
  start: '20261201'
  end: '20261203'
selection:
  forecast_hours:
    by: init
    0: {start: 6, end: 48, step: 6}
    12: [6, 12, 18, 24]
```

Forecast-hour schedules use the initialization hour by default; explicitly
set by: valid to key leads by valid hour. The schedule axis is independent of
dates.by. Hours not listed in a schedule are not selected. Additional
init_hours/valid_hours filters intersect the schedule. Date rollover is
calculated from valid time minus lead (or vice versa); lagged plot models are
filtered by their nominal comparison times. Verification requires explicit
leads and at least one hour selection or schedule; plotting can omit these
to discover matching records. A schedule changes plot title/filename only
for schedule-based selections; exact requested and retained combinations are
recorded in the plot manifest.

## Verification inputs and observations

Common forecast input settings live in input; a model may override the
input mapping. Specify root and optionally template (one product) or
templates.surface/templates.pressure. Existing EVS product templates apply
when omitted. Template fields include init_date, cycle, fhr, valid_date,
valid_hour and member. For known operational models, omitted root or auto
uses the machine profile's forecast_roots. Custom experimental identifiers
must specify a path; they cannot silently use operational forecasts.

Observation source settings may be grouped as follows. Omit roots to use
machine defaults; a supplied path takes priority. All paths may be absolute or
relative to the declaring YAML and support defined environment variables.

| Observation group | Settings |
| --- | --- |
| prepbufr | root, metar_source (auto, nam, rrfs; legacy no-cache default rrfs) |
| ccpa | root, input_accumulation_hours (1, 3, 24) |
| mrms | raw_root, prepared_root, use_prepared, input_accumulation_hours |
| nohrsc | root |
| spc | raw_root, prepared_root, use_prepared, outlook_root |

MRMS and SPC prefer already prepared inputs automatically when available.
Omitting use_prepared is automatic, false forces preparation from raw data,
and true requires prepared observations (no raw fallback or raw HPSS fetch).
For radar, optional SPC outlooks use their own source settings. Missing
optional outlooks may still be omitted. Use input_accumulation_hours to
select the actual precipitation bucket duration, not the target accumulation
(which is specified under verification.precip). Omitting it uses the
existing EVS-compatible bucket fallback; explicit durations must be
compatible with the requested accumulation. MRMS supports 1, 3 and 24 h
inputs where available; CCPA archive availability varies.

Common observations.evs_prep_root selects an alternative prepared-data root.
observations.prepared_cache is false by default; true uses a private cache
under output.root, or specify a private absolute cache path. The archive
mapping accepts root (private cache directory) and forecasts (false unless
opted in for operational forecasts). Run `fetch --preview` for an offline preview before
plain `fetch` (submit a transfer if needed). Native-only fetch uses input.products and no verification
section; the product list may be set separately for each model.

## Multiple models and overrides

The global request applies to all selected models. Model input settings and
overrides.selection/dates are applied independently, with recursive mapping
merge and whole-list/range/schedule replacement. A null optional selection
clears an inherited filter. Different models can have different time
schedules. Each model/task runs separately; there is still one verification
family per request (grid2obs can select both METAR and RAOB). The scientific
EVS family builders continue to validate supported domains, observations,
forecast lead maxima, variables and accumulation schedules.

The number of tasks requiring new submission is checked against --max-submit.
Those tasks must pass input and collision checks before staging; all are
staged/written before any qsub. Previously completed tasks and active attempts
are skipped; confirmed failures are retried automatically. A qsub failure can
leave previously accepted jobs queued, and an ambiguous submission is blocked
rather than guessed. Use `stats status REQUEST.yaml` to review task states.
Legacy YAML syntax uses the same new output and retry conventions.

## Compatibility

Prefer name/models/dates/selection, and plotting instead of plots. Older
experiment/model/forecast and plots/datasets syntax remains accepted. Plot
model, file_model, experiment and style.extends are older aliases/settings;
prefer use_name, a literal custom filename template, verification_request
and style.base respectively. The legacy stat_files source is an alias of
custom; supplying an explicit files list implies custom. Duplicate keys,
unknown major sections, misplaced options, and incompatible combinations
raise actionable errors. Internal resolved manifests preserve existing
field names for scientific and cached rendering compatibility.
