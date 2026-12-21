# Retro forecast and observation retrieval (WCOSS2)

For retro verification, you may already have your experiment forecasts but
need observations that are no longer available on disk. In this case you can
retrieve the missing observations from HPSS. You can also request archived
operational forecasts for supported products. Existing local data take
priority, including prepared EVS observations when permitted by the request.
The archive lookup will not replace experimental forecasts with operational
ones. You do not need to retrieve anything for a plotting-only request.

Add this to a normal statistics YAML:

```yaml
archive:
  root: /lfs/h2/emc/vpppg/noscrub/${USER}/verif-regional-inputs
```

The preferred key is `archive.root`. The earlier spelling `archive.cache`
remains accepted for existing requests; do not specify both.

Choose a **private, user-owned** directory (mode 700) with suitable quota and
retention. Fetch creates it if absent. It contains raw files, some with
restricted access. Do not publish the cache or share the PrepBUFR files.
Use the existing `observations` settings to specify local inputs, disable EVS
prep, or select a different prepared source. With archive access enabled,
missing CCPA and NOHRSC roots default to the machine's local operational
roots before checking the cache.

```bash
python drivers/driver.py stats fetch request.yaml --preview # offline preview
python drivers/driver.py stats fetch request.yaml           # one PBS transfer job if needed
# Wait for it to finish successfully.
python drivers/driver.py stats plan request.yaml
python drivers/driver.py stats submit request.yaml
```

`fetch --preview` makes no HPSS calls and writes no files. Plain `fetch` submits a transfer if needed; the older explicit `--pbs` flag remains accepted. Preview lists
the requested missing inputs (up to twelve examples), not all available
archives. `plan` likewise does not contact HPSS. These commands can be
used with an incomplete forecast archive to prepare observations first.
They still require valid statistics settings and the pinned EVS code.

The transfer job uses the machine profile's account, `transfer.queue`,
`transfer.walltime`, and `transfer.logs`. On WCOSS2 the default queue is
`dev_transfer`. `fetch ... --execute` is available **inside a transfer
job** or on an approved transfer node, not for large tape work on logins.
Do not edit the requested YAML or software while a job is pending/running.

## Input coverage

The following exact archive members were confirmed in supplied HPSS
listings on December 17, 2026; this is not a guarantee for every date.
The live transfer tests also retrieved CCPA, NAM/RRFS PrepBUFR, GDAS
PrepBUFR, Alaska MRMS QPE and REFC, and NOHRSC. Repeating the requests
reused all seven files. Historical NAM PB2NC and other scientific
statistics tests still need suitable forecasts.

| Product | Member example |
| --- | --- |
| CCPA | May 6, 2024: `12/ccpa.t12z.03h.hrap.conus.gb2` |
| METAR (NAM) | May 6, 2024: `nam.t12z.prepbufr.tm03` |
| RAOB (GDAS) | May 6, 2024: `gdas.20240506/12/atmos/gdas.t12z.prepbufr` |
| METAR (RRFS) | Dec 9, 2026: `rrfs.t03z.prepbufr.tm00` |
| MRMS Pass2 | Dec 9, 2026: Alaska, Hawaii, Caribbean 3 h products |
| MRMS radar | Dec 9, 2026: Alaska/CONUS reflectivity and CONUS echo top |
| NOHRSC | Dec 9, 2026: CONUS 6 h and 24 h snowfall ending 12Z |
| SPC outlook | Dec 9, 2026: three categorical outlook ZIPs |
| SPC reports | Exact operational CSV path is checked; absent in the sampled Dec 9 DCOM archive. Local CSV or prepared LSR/PPF required if absent. |

METAR with `archive` enabled defaults to
`observations.metar_source: auto`: use NAM before 2026-07-13,
RRFS thereafter. This transition follows the inspected workflow and is
not an assertion that RRFS PrepBUFR never exists earlier. To keep a
comparison consistent or use a different available source, set
`metar_source: nam` or `rrfs` explicitly. Without `archive`, the
existing RRFS default is unchanged. Historical NAM uses the time-marked
file from the next synoptic cycle (09Z uses 12Z tm03; 21Z uses next-day
00Z tm03) and EVS subset preprocessing/PB2NC. No arbitrary substitution
between sources after an HPSS lookup fails.

CCPA/MRMS accumulation selection uses complete local or cached bucket
sets. HPSS searches complete alternatives in priority order if needed.
For example the sampled CCPA archive contains 1/3/6 h HRAP files;
24 h can be built from complete 3 h or hourly buckets when no direct
daily file exists. Never fill a missing observation bucket with zero.
Radar selects the closest archived timestamp within 15 minutes, earlier
when tied; search both archive days when the window crosses midnight.
Optional outlooks can be absent; absence of a required observation is
a failure, not a zero-event case.

## Archive selection and reuse

The profile's `paths.runhistory_root` defaults to
`/NCEPPROD/hpssprod/runhistory` for the sampled observation archives.
Resolve storage date, product and cycle, then select an exact member
from a listing of the unique versioned tar. Ambiguous names and failed
or incomplete listings are errors. Different archive naming families
and retention tiers may require new explicit rules; an inaccessible
archive is not proof that data never existed.

Files are grouped by archive, extracted under an isolated temporary
directory and checked for size and basic file framing/format (including
CRC for compressed products) before publishing. This is not a full
scientific field/valid-time validation; MET and the stats workflow
perform additional checks when the inputs are used. A lock prevents
concurrent fetch jobs from writing the same cache. No existing files
are overwritten. The cache's `history.jsonl` lists source tar, exact
member, relative destination, size and retrieval time. Successful
archives remain available if another request fails. Retry fetch to
obtain the missing inputs. Do not modify the cached contents manually.
No automatic cache deletion; remove unneeded files deliberately, after
checking that no active jobs need them.

## Historical operational forecasts

Add `forecasts: true` under `archive` only when you intend to use actual
operational forecasts. For example, in a normal statistics configuration:

```yaml
model:
  id: rrfsmem1
  verification_profile: rrfsmem
  member: 1

input:
  root: auto  # use the machine's operational root, then the private cache

archive:
  root: /lfs/h2/emc/vpppg/noscrub/${USER}/verif-regional-inputs
  forecasts: true
```

Use `input.root: archive` to use the cache without checking the real-time
operational directory. An explicit root is permitted only when it equals
the machine's configured operational root or the cache's forecast
directory. Custom model IDs, custom templates and prepared severe
forecast inputs cannot opt into operational substitution. For experiment
data, omit `forecasts` (or set it false); your forecast roots and
templates remain untouched.

The same `fetch` command now collects required forecast and observation
files, including all required accumulation leads, without changing their
grids. `plan` still does not query HPSS. The forecast rules select an
exact member by product, cycle, lead, domain and REFS member, within the
unique versioned tar in the relevant tier. Cached forecasts live in
`archive.root/forecasts` with their native filenames and COM layout.
No operational RRFS/REFS forecast archive rule is claimed before November
3, 2026. Versioned tar names and the following retention tiers were
identified in the supplied listings, not inferred from every date.

| Forecast product | Tier | Coverage from sampled member lists |
| --- | --- | --- |
| REFS member | Five-year | m001 CONUS surface and pressure, Nov 26 |
| HRRR | Standard | CONUS pressure, Dec 9. No surface file in the sampled wrf tar. |
| RRFS control | Five-year | NA surface and pressure, Nov 26. The requested regional product must exist exactly; NA is never renamed to CONUS/AK/HI/PR. |
| RAP | Two-year | awip32, Dec 9; awp130 tar names found but member names not tested. |

Live transfers also retrieved REFS m001 CONUS surface, HRRR CONUS
pressure and RAP awip32 at F003. The REFS METAR statistics preflight
passed with both historical inputs; no live statistics run is claimed.

Other regions, cycles and leads use the same exact-member search where
the naming rule applies. They are not all confirmed. A missing archive
or missing member blocks retrieval instead of substituting a different
forecast. In particular, precipitation and severe accumulations cannot
run if any required forecast is absent. RAP statistics are not currently
implemented in this wrapper.

To request native products without a statistics configuration, use
`fetch` with a YAML like this (no verification/output section needed):

```yaml
experiment:
  name: rap_archive
  init_date: '20261209'
  cycle: 0
  forecast_hours: [3, 6]
  domain: conus

model:
  id: rap
  verification_profile: rap

input:
  root: archive
  products: [awip32]

archive:
  root: /lfs/h2/emc/vpppg/noscrub/${USER}/verif-regional-inputs
  forecasts: true

machine:
  profile: ../machines/wcoss2.yaml
```

For RRFS native NA files use `domain: na`, `verification_profile: rrfs`
and `products: [surface]` or `[pressure]`. This is a data transfer only,
and the files can be large; it does not establish compatibility with
regional statistics. HRRR and REFS use `surface` and `pressure` with
their native domain selections. The RAP native grids are preserved even
though the request uses `domain: conus`. Inspect available space before
submitting large requests. Online sources (AWS/NOMADS and SPC reports)
are deferred pending site policy and product equivalence checks.

## Small WCOSS2 validation batch

`python tests/integration/historical_observations.py NEW_DIRECTORY`
writes seven requests using a common cache and intentionally unavailable
local observation roots. These are not general-purpose experiment
examples; they target the members shown above. Fetch and inspect the
cache first. For the 2024 requests, use Shun's existing control forecasts
if the required product and lead are available. Do not submit 2026 stats
cases unless the corresponding forecasts still exist.

Initial validation: compare the manually extracted CCPA bytes against the
fetch result, repeat fetch with no transfer, then validate NAM 09Z and
GDAS 12Z in actual PointStat jobs. Check valid-time and observation counts
for the historical NAM PB2NC output. Confirm other downloaded files
against archive index sizes and use representative stats runs where
forecast data remain available.

### Minimal forecast transfer test

`python tests/integration/historical_forecasts.py NEW_DIRECTORY PRIVATE_CACHE`
generates three requests: REFS member 1 F003 CONUS surface with
METAR statistics settings, HRRR F003 native CONUS pressure, and RAP
F003 native awip32. The REFS request additionally fetches the matching
RRFS observation if absent. These test the three archive tiers without
large NA forecast downloads. For the REFS test only, use plan and submit
after the transfer if all required inputs are available.
