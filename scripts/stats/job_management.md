# Jobs, resources and output

Use explicit workflow commands:

    python drivers/driver.py stats plan REQUEST.yaml
    python drivers/driver.py stats submit REQUEST.yaml
    python drivers/driver.py stats status REQUEST.yaml
    python drivers/driver.py plot plan REQUEST.yaml
    python drivers/driver.py plot submit REQUEST.yaml
    python drivers/driver.py plot status REQUEST.yaml

The former unprefixed verification commands, including fetch, remain aliases.
Use `stats fetch REQUEST.yaml` for a transfer (`--preview` only lists missing inputs); it has its own machine
transfer settings and the existing archive cache/history. It is not a
verification task and does not publish STAT files.

## Allocation and scratch

Resources and scratch locations are set in the machine YAML by default.
If you know that a particular job needs more memory or less walltime, you can
override those settings in the request. Request settings take precedence over
the machine profile, which takes precedence over code defaults. Both job
types accept:

    resources:
      memory: 8gb
      walltime: '00:30:00'
    scratch:
      root: /path/to/scratch
      keep_on_success: false

Account, queue, memory, walltime, cpus and threads may be set in
machine.resources or request.resources. Threads must be at least one and no
greater than cpus. Additional CPUs are an allocation, not automatic task
parallelism. OMP_NUM_THREADS follows the setting; MET or external libraries
may not use all threads. The old flat machine keys are still accepted, but
resources takes precedence. machine.transfer supports account, queue, memory,
walltime, cpus, threads and logs; omitted account inherits the compute account
and other omitted values use transfer-specific defaults. No per-request
transfer resource overrides are needed. A machine without a scratch root
uses a private attempt directory under output.root/.scratch; WCOSS2 has a
separate STMP root. Relative scratch paths resolve against the declaring YAML.

## Results and records

    output.root/name/
      stats/model/case/           # STAT files (verification only)
      products/model/case/        # final products if requested, e.g. SSPF
      plots/                      # plotting only
      plot_data/                  # aggregated CSVs, not raw or scratch data
      jobs/
        configuration.yaml        # effective request/configuration snapshot
        request.json              # ownership + configuration guard
        tasks.json                # requested verification task inventory
        model/case/               # verification; plots have one job at jobs/
          manifest.json           # last successfully published output
          status.json             # latest attempt state
          attempts/001/
            configuration.yaml
            manifest.json         # staged verification inputs
            attempt.json          # execution/scratch paths
            status.json
            run.pbs
            run.log
        ...

The environment/EVS adapters run inside a unique attempt scratch directory.
The existing runners write their usual work/input paths inside it. Final
files are copied to an immutable generation under the experiment's hidden
.published directory. The familiar stats/model/case, products/model/case,
plots and plot_data directory paths are relative symbolic links switched
only after a full generation has been validated. This avoids duplicating
large final files and preserves prior successful generations during forced
recomputation. Use `find -L` when searching these final directories with GNU
find; normal ls, shell globs and plotting discovery work through them.
Do not move/edit individual managed generations or delete .published while
keeping its public links. Move or remove the whole experiment (after all
jobs stop), not individual generation files. Old successful generations are
retained intentionally, so forced recomputation may increase storage.
Native STAT discovery uses committed manifests, not links or intermediate
files. An explicit custom file pattern is the user's responsibility.
Old verification manifests/work trees are still readable with a completion
warning; old plot directories still work with cached rendering.

After a successful publication and recorded completion, remove that attempt's
scratch unless scratch.keep_on_success is true. Failed attempts retain scratch
for diagnosis, subject to system scrub policies. Failed scratch is not silently
deleted after a later retry; clean it only after checking the corresponding
attempt is inactive. PBS logs, attempt metadata and prepared-cache usage
records remain under jobs. Detailed intermediate METplus logs are available
in retained scratch. The separate opt-in prepared cache and archive cache are
not removed during scratch cleanup.

## Status, retries and protection

Plan checks settings and file existence, not PBS history. Status queries PBS
only for nonterminal attempts. A successful publication is required for
completion; a .stat file or scheduler exit code alone is not enough.
Confirmed terminal failures or interruptions are eligible for retry.
When PBS history has expired or a submission was not confirmed, state is
unknown and automatic duplicate submission is blocked. Confirm the job
state using PBS/administrative tools; do not remove tracking or scratch while
a job might be active. A fresh experiment name is safe for intentional
separate recomputation, but will create independent work.

Run the same submit command again to skip active/completed tasks and submit
unsubmitted or confirmed failed tasks. --max-submit counts only newly needed
verification jobs. --force also recomputes completed tasks, but never bypasses
an active/uncertain submission or changed scientific configuration. Resource
and scratch changes do not require a new name. Change the experiment name
when changing input roots, selected dates/cycles/leads, variables or other
scientific request settings. New STAT attempts never append partial output.
The existing prepared cache may reuse validated preparatory products; plotting
can reuse a completed prior aggregation after a rendering failure if the
discovered input membership, sizes, modification times, configuration and
aggregation code/schema signature still agree. An incomplete aggregation is
recomputed. An aggregate-only successful request can be redrawn with
`plot render EXPERIMENT_DIRECTORY` without re-reading STAT files.

Status and submission records are updated under a short filesystem lock. Jobs
are reserved before qsub and each attempt is independently identified. Use
the driver to submit whenever possible. An externally submitted write-job
script cannot report its PBS ID before it starts; a superseded or duplicate
script refuses to run. Legacy output without tracked completion is not
adopted automatically. The staged EVS dependency files and known Git revision are checked before
and after MET/METplus runs. Newly staged scientific jobs execute a small
content-addressed copy of the wrapper in `jobs/source/`; they also record
input and runtime provenance. Keep EVS, external data and installed
software stable while jobs are queued or running. See [regression and
reproducibility](regression.md) for details and limits. Automatic PBS
resource estimation, failed-scratch eviction and finer-grained METplus
checkpointing are not implemented.

## WCOSS2 smoke check

Use `python tests/integration/job_management.py prepare YYYYMMDD NEW_DIRECTORY`.
It creates two small tasks and a matching native plotting request; no PBS jobs
are submitted. Optionally run its `fail NEW_DIRECTORY` command to stage tasks
and deliberately fail one synthetic attempt before the real submission. Submit
the stats YAML normally, check status, submit again (completed tasks skip),
then submit the plotting YAML. Run the helper's `check NEW_DIRECTORY` after
all jobs have finished. No historical archive transfer is needed; choose a
recent date for which the requested input files exist.

### Preflight summaries and scheduler names

Statistics and plotting preflights report errors, warnings and blockers in
that order. A skipped optional GRIB inventory check is a warning, not a
scientific pass. Missing required inputs remain errors. Uncertain statistics
tasks remain ineligible for submission; other eligible tasks may proceed.
Native plotting warns if the selected models have unfinished tasks in the
source verification request (the warning covers the whole source, so it
can include cases outside the plot selection). Only published STAT files
are read, and intentionally plotting a completed subset is allowed.

Statistics PBS display names show a compact model identifier, forecast lead,
and stable four-character task tag, e.g. `vr_basf006_2abc`. Full model,
date, observation, experiment and attempt details remain in the job records.
