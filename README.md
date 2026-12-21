# verif-regional

Regional deterministic and individual-member verification for model developers.
Verification uses pinned EVS CAM scientific settings, MET and METplus; plotting
can independently read verif-regional, operational EVS or custom MET STAT files.

## Checkout and setup

```sh
git clone --recurse-submodules https://github.com/MarcelCaron-NOAA/verif-regional.git
cd verif-regional
git submodule status
```

For an existing checkout after pulling or switching branches, use
`git submodule update --init --recursive`. Do not update the EVS submodule to
a moving branch as part of ordinary use.

WCOSS2 is the tested machine profile. Review the account, queue, environment
setup script, EVS fix directory, forecast/observation/archive roots and scratch
settings in `parm/machines/wcoss2.yaml`. Access to the fixed grids and masks and
the relevant forecasts and observations is required. Its module environment
uses the versions declared by the pinned EVS tree's `versions/run.ver`.
An optional external matching EVS checkout can be selected using
`VERIF_REGIONAL_EVS_ROOT` (both workflows), or `stats --evs-root` as a
statistics-command option. This changes scientific dependencies; it is not an
automatic upgrade.

Python 3.8 or later and PyYAML are needed for planning, retrieval and job
management. Statistics execution also requires the EVS CAM MET/METplus and
BUFR runtime, including NumPy, pandas and netCDF4 where the selected upstream
helpers use them. The site environment loads the corresponding modules;
`wgrib2` provides optional forecast inventory checks. Plotting needs NumPy,
pandas, Matplotlib and the MET STAT header-table files matching the input STAT
versions. METcalcpy is optional, has limited adapter coverage and is not
required by the default native metric backend. Plotting alone does not require
forecast GRIB files or observation archives.

## Run

Copy a suitable YAML from the [examples guide](parm/examples/README.md) and edit its dates,
output name/root and any model or machine overrides. Verify paths against the
machine; example dates are not a promise of data retention. When copying a YAML
to another directory, update its relative `machine.profile` path (or use the
absolute path to the machine YAML).

```sh
python drivers/driver.py stats plan MY_STATS.yaml
python drivers/driver.py stats submit MY_STATS.yaml
python drivers/driver.py stats status MY_STATS.yaml

python drivers/driver.py plot plan MY_PLOTS.yaml
python drivers/driver.py plot submit MY_PLOTS.yaml
python drivers/driver.py plot status MY_PLOTS.yaml
```

These are independent workflows. Normal resubmission retries confirmed
failures without resubmitting completed or active tasks. Output lives under
`output.root/name/`; published stats, plots, plot-ready CSVs and job records
are separated. Set a new name for a changed scientific experiment.

Use `stats list-settings`, `stats list-variables --model rrfs --obs metar`,
`plot list settings`, `plot list variables` and `plot inspect MY_PLOTS.yaml`
for discovery. `stats plan` and `plot plan` do not submit jobs or access HPSS.
Use `stats fetch MY_STATS.yaml --preview` to preview missing archive inputs, and
`stats fetch MY_STATS.yaml` to submit an archive transfer if needed.

## Documentation

- [Example requests and quick start](parm/examples/README.md)
- [YAML request settings](scripts/stats/configuration.md)
- [Resources, outputs, retries and status](scripts/stats/job_management.md)
- [Independent observation preparation](scripts/stats/data_independence.md)
- [Historical inputs and HPSS](scripts/stats/historical_data.md)
- [Plotting](scripts/plots/README.md)
- [EVS maintenance and compatibility](scripts/stats/evs_compatibility.md)

## Development

```sh
python -m unittest discover -s tests -v
```

The local suite uses temporary fixtures and mocked executables/scheduler calls,
not actual PBS submissions. The EVS compatibility checks use the initialized
submodule or an explicit external EVS tree. They do not establish scientific
equivalence for a new EVS revision; that requires representative WCOSS2 tests.
Custom verification domains, additional machines and ensemble statistics are
future development.

For reproducible comparisons, see [Scientific regression and reproducibility](scripts/stats/regression.md).
