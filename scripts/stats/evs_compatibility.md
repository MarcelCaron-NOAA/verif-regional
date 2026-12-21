# EVS compatibility and maintenance

Use EVS as the source of scientific settings and helper algorithms, not a
second maintained copy of EVS inside verif-regional. The submodule revision is
a tested dependency. The initial WCOSS2 developer release uses the EVS pin
`9b92ab30fe7df2226cdb26cdeb45dd59a2b2f0d9` from the data-independence
validation. It declares MET 12.0.1 and METplus 6.0.0 in `versions/run.ver`.
The machine setup script loads those versions; do not assume the same module
names or fixed-file layout on another machine. Package dependencies are listed
in the [repository README](../../README.md).

## Compatibility boundaries

- Statistics currently support RRFS, HRRR and individual REFS members, not
  RAP statistics. A custom forecast ID uses one of these EVS profiles with
  its own input path/template. Plotting may use existing RAP STAT records.
- Grid2obs is CONUS METAR/RAOB. RRFS/REFS RAOB requests may stage both pressure
  and surface products; their EVS variable set chooses the product.
- Precipitation supports CONUS CCPA and regional MRMS for supported nests.
  Radar supports CONUS REFC/RETOP and Alaska REFC. Snowfall and deterministic
  surrogate severe use their existing CONUS configurations.
- Scientific settings come from EVS's profile configs and variable catalogs;
  a few wrapper mappings reproduce upstream orchestration (forecast
  filenames, applicable windows, grid names, neighborhood choices).
  Recheck those mappings when updating the pin. Consult the supported request
  examples and plan output for actual restrictions.
- Neither a successful local plan nor the offline tests replace real METplus
  runs. Input fields, actual record populations and scientific parity must
  be checked separately. METcalcpy is not a required plotting dependency and
  the optional alternative backend has not been validated on WCOSS2.

Planning checks selected EVS dependencies, machine setup paths, input paths
and applicable fixed assets. It does not load modules or open GRIB payloads
unless a field inventory is requested. The staging manifest records the EVS
Git revision (when the tree is a checkout), hashes of the selected files and
the versions declared in `versions/run.ver`. The attempt runner checks those
hashes and the known revision before starting METplus. An extracted EVS tree
does not inherit the surrounding repository's Git identity.

This is not an immutable snapshot of the entire software stack. Keep the
wrapper, EVS and installed runtime stable until all jobs finish. If deliberately
changing scientific code or configurations, use a new experiment name. Record
actual installed software versions for scientific regression work.

## Updating the pin

Start with a clean wrapper checkout on a dedicated branch. Ensure no
verification jobs are using that checkout. Inspect the upstream diff and
choose a specific EVS commit rather than tracking the latest develop branch:

```sh
git submodule update --init --recursive
git -C evs fetch origin
git -C evs log -5 --oneline
# After reviewing the desired commit:
git -C evs checkout --detach EVS_COMMIT_SHA
git diff --submodule=log
```

Run the offline compatibility check from the repository root:

```sh
python -m unittest discover -s tests -p test_evs_dependencies.py -v
```

It checks scoped dependency lists for the three profiles and five families,
along with staging multiple forecast products and accumulation leads. Run
the full local suite and the relevant WCOSS2 scientific regression cases
before accepting an upgrade. If the revision changes data templates, module
requirements, masks, variable definitions or METplus configurations, review
the corresponding adapter instead of silently substituting another product.
Only then stage the EVS gitlink and commit the pin change. Do not commit
unrelated edits inside the EVS submodule.

When using a fresh clone for a smoke test, initialize submodules, use the
site profile, run the offline check above, then plan an available existing
verification and plotting request before submitting. A new clone need not
rerun a completed experiment just to check setup.
