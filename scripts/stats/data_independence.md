# Observation preparation and regional stats

Verification uses EVS scientific code and site fix files, but it does not
require EVS to have prepared your observations. Use the pinned EVS submodule
(9b92ab30fe7df2226cdb26cdeb45dd59a2b2f0d9). The previous RRFS Alaska
precipitation template names the CONUS product. See the
[configuration guide](configuration.md) for current observation settings.

## Choosing data

For radar, severe verification and regional MRMS precipitation, omit the observations block for site defaults. WCOSS2 searches the prepared tree first and then local raw files. Planning does not retrieve from HPSS; see [retro retrieval](historical_data.md) if inputs are missing. Override individual machine paths in the request, for example:

```yaml
observations:
  evs_prep_root: /alternate/prep/cam
  mrms:
    raw_root: /data/mrms
  spc:
    raw_root: /data/dcom
```

For example, to force raw MRMS and SPC observations use:

```yaml
observations:
  mrms:
    use_prepared: false
  spc:
    use_prepared: false
```

Omit use_prepared for automatic selection, or set it to true to require
prepared observations. The driver chooses a complete set of precipitation
buckets from one layout, preferring prepared data, and does not mix incomplete
sets. Older flat roots and mrms_layout remain supported for existing YAMLs;
see the configuration guide before mixing old and new settings.

For severe forecasts, input.severe_source defaults to raw. The explicit prepared option is independent of observation selection. To make SSPF before reports arrive, use raw forecasts and replace the verification section with:

```yaml
verification:
  severe:
    prepare_only: true
```

The final SSPF is published under `output.root/name/products/model/case/`; the runner's printed intermediate path under scratch work/sspf may be removed on success. The existing prepared reader expects the EVS archive naming convention. A custom model ID may need a symlink into that layout for subsequent reuse.

Raw radar uses the nearest observation within 15 minutes, earlier on ties, and the EVS regridding configuration. Severe uses the SPC report date at the start of the 12Z–12Z window. If either requested LSR or PPF product is missing, prepare the requested pair together. A missing report file blocks verification. Empty reports never imply an all-zero field. For CONUS radar and severe jobs the planner lists the three relevant outlook dates. Missing optional issues leave the remaining regions in place. The upstream helper processes its full grid set. Supply the EVS fix masks for those grids. If EVS produces no masks, a readable categorical shapefile with zero records or only "No Thunderstorms Forecast" labels is skipped. Other unexplained missing masks stop the job.

## Forecasts and checks

RRFS and individual REFS members support regional precipitation requests for ak, hi and pr using MRMS Pass2. HRRR MRMS precipitation covers ak. Radar covers conus (REFC, RETOP) and ak (REFC). WCOSS2 comparisons of prepared and raw inputs passed for RRFS Alaska, Hawaii and Puerto Rico precipitation and CONUS and Alaska radar. Other supported model/domain combinations were not all tested independently. Other families retain their previous domain limits.

Use input.root and input.template or input.templates.surface/pressure to select an experiment. The model key is the experiment identity; verification_profile chooses the EVS profile. For differing lead schedules use selection.forecast_hours:

```yaml
selection:
  init_hours: [0, 1]
  forecast_hours:
    by: init
    0: [3, 6, 12, 24]
    1: [3, 6, 12]
```

A single forecast path cannot represent multiple init/lead combinations. Distinct paths are not checked for identical content. Optional --check-fields uses wgrib2 if available. For gridded data it checks forecast field names for precipitation, radar and raw severe only. MET validates levels and accumulation details. Planning uses file names, nonempty-file checks and selected dependencies. It cannot certify NetCDF contents or numerical agreement.

## WCOSS2 test

Run python tests/integration/data_independence.py YYYYMMDD NEW_DIRECTORY --reports YYYYMMDD. The first date is a recent RRFS initialization with 00Z F012 and 12Z F024 products. The second is a 12Z initialization with reports available for the ensuing 24 hours. The script writes separate YAMLs and plan logs, never submits, and exits nonzero if any plan fails. Review the source lines in the auto plans before comparing against raw. If both use raw inputs this is not an independent reference. Compare masks, valid windows, record counts and STAT values using matching inputs. Select new experiment names for reruns.
