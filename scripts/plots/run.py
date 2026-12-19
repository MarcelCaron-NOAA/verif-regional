#!/usr/bin/env python3
"""Standalone plotting orchestration. All scientific and graphical tools live in ush/plots."""
import argparse
from pathlib import Path
import json
import os
import re
import sys
import shlex
import subprocess
from time import perf_counter
import yaml

ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
from ush.plots.configuration import resolve, TYPES, FAMILIES


def output_dir(cfg):
    return Path(cfg.get('output',{}).get('root') or Path.cwd()/'plots') / cfg['name']


def save_json(path, obj):
    path.write_text(json.dumps(obj,indent=2,default=str,allow_nan=True)+'\n')



def check_requests(cfg, report=False):
    """Validate inexpensive request semantics without opening STAT files."""
    from ush.plots.configuration import integer_choices
    from ush.plots.plot_specs import requests, candidate_types
    from ush.plots.selection import FIELD_FILTERS, NUMERIC_FILTERS
    from datetime import datetime
    from ush.configuration import forecast_leads
    known=set(FIELD_FILTERS)|set(NUMERIC_FILTERS)|{
        'dates','type','family','variables','metrics','observation','thresholds','obs_thresholds',
        'line_type','hour_axis','neighborhood_units','grid_spacing_km','verification_grid',
        'processing','appearance','models'}
    for location,items in [('selection',cfg.get('selection',{}))]+[(f'plots[{i}]',p) for i,p in enumerate(cfg['plots'],1)]:
        unknown=set(items)-known
        if unknown:
            from difflib import get_close_matches
            suggestions=[]
            for key in sorted(unknown):
                close=['neighborhood_widths'] if key=='neighborhoods' else get_close_matches(key,known,n=1,cutoff=.5)
                suggestions.append(key+(f' (did you mean {close[0]}?)' if close else ''))
            raise ValueError(f'{location}: unrecognized setting(s): {", ".join(suggestions)}. See plot list settings.')
    warnings=[]
    for spec in requests(cfg):
        if spec['family']=='severe' and spec['variable'].upper()=='MXUPHL':
            raise ValueError('MXUPHL is raw updraft helicity, not the EVS surrogate-severe STAT variable. Use variables: [SSPF] and see plot describe severe.')
        types=candidate_types(spec)
        if spec['family']=='severe' and spec['variable']=='Prob_MXUPHL25_A24_geHWT' and all(t in ('NBRCTC','NBRCNT','CTC','CTS') for t in types):
            from ush.plots.configuration import choices
            if spec.get('interp_methods') and 'NBRHD_SQUARE' not in [str(x).upper() for x in choices(spec['interp_methods'])]:
                raise ValueError('Surrogate-severe neighborhood scores require interp_methods: [NBRHD_SQUARE] (not BILIN). See plot describe severe.')
        dates=spec.get('dates',cfg['dates'])
        if dates['by'] not in ('init','valid') or datetime.strptime(str(dates['end']).replace('-',''),'%Y%m%d')<datetime.strptime(str(dates['start']).replace('-',''),'%Y%m%d'):
            raise ValueError('Invalid plot dates: expected init or valid and start <= end')
        for key in NUMERIC_FILTERS:
            if spec.get(key) is None: continue
            vals=forecast_leads(spec[key]) if key=='forecast_hours' else integer_choices(spec[key])
            if not vals or any(v<0 or (key in ('init_hours','valid_hours') and v>23) or (key in ('neighborhood_widths','interp_points') and v==0) for v in vals):
                raise ValueError(f'{key}: invalid selection {spec[key]}')
        if spec['type']=='vhrmean' and spec.get('hour_axis','valid') not in ('valid','init'):
            raise ValueError('hour_axis must be valid or init')
        if spec['processing'].get('aggregation') not in ('evs','pooled','case_mean'):
            raise ValueError('processing.aggregation must be evs, pooled or case_mean')
        if spec['processing'].get('confidence_intervals',{}).get('enabled') and spec['type'] in ('perfdiag','roc'):
            raise ValueError(f'{spec["type"]}: confidence intervals are not supported')
        if report:
            metric_text=', '.join(spec['metrics']) or 'POD, POFD'
            print(f'  {spec["type"]}: {spec["family"]}/{spec["variable"]} ({metric_text}); line types: {", ".join(types)}')
            if spec['type']!='fhrmean' and not spec.get('forecast_hours'):
                warnings.append(f'{spec["type"]}/{spec["variable"]}: no forecast_hours specified; different leads will produce separate figures.')
            if spec['type'] in ('perfdiag','threshmean') and spec.get('thresholds') is None:
                print('    All matching thresholds selected; different operators produce separate figures.')
            definitions=cfg.get('variable_definitions',{})
            obs=spec.get('observation')
            if spec['family']=='grid2obs' and str(obs).lower()=='metar' and spec['variable'].upper()=='PTYPE': obs='ptype'
            cases=[v for k,v in definitions.items() if k.startswith(spec['family']+'_') and (not obs or k==spec['family']+'_'+str(obs).lower())]
            if not any(spec['variable'] in c.get('PSTD' if kind=='PCT' and 'PCT' not in c else kind,{}) for c in cases for kind in types):
                warnings.append(f'{spec["family"]}/{spec["variable"]}: no catalog match for {", ".join(types)} and the selected observation. A literal STAT field name is allowed; confirm with plot list variables or plot inspect --available.')
    return list(dict.fromkeys(warnings))


def run(cfg, action, all_files=False, available=False):
    from ush.plots.ingestion import discover, schema_directory, load_family, inspect_family
    from ush.plots.selection import prepare
    from ush.plots.plot_specs import requests, prepare_figures
    families=list(dict.fromkeys(item['family'] for item in cfg['plots']))
    if action=='plan':
        print(f'Plot request: {cfg["name"]}\nOutput: {output_dir(cfg)}')
        print('\n'+'-'*72+'\nPlot settings\n'+'-'*72)
        warnings=check_requests(cfg,report=True)
        errors=[]
        blockers=[]
        out=output_dir(cfg)
        existing=[p for p in (out,out.parent/(out.name+'.submission')) if p.exists()]
        if existing:
            blockers.append(f'Experiment already exists: {existing[0]}. Choose a new name in your YAML.')
        # Check the same PBS profile as submit, if one was supplied. Direct
        # execution does not require a machine profile.
        if cfg.get('machine',{}).get('profile'):
            try:
                pbs_settings(cfg)
            except (ValueError,KeyError,OSError,TypeError) as exc:
                errors.append(f'Machine profile: {exc}')
        print('\n'+'-'*72+'\nInput STAT files\n'+'-'*72)
        from ush.plots.configuration import family_models
        for family in families:
            for ident in family_models(cfg,family):
                try:
                    files=discover(cfg,ident,family)
                except (ValueError,KeyError,OSError) as exc:
                    errors.append(str(exc))
                    print(f'{ident}/{family}: unavailable')
                    continue
                print(f'{ident}/{family}: {len(files)} STAT files\n  first: {files[0]}\n  last:  {files[-1]}')
        print('\n'+'-'*72+'\nPreflight summary\n'+'-'*72)
        print(f'Warnings: {len(warnings)}   Errors: {len(errors)}   Blockers: {len(blockers)}')
        for warning in warnings: print(f'  WARNING: {warning}')
        for error in errors: print(f'  ERROR: {error}')
        for blocker in blockers: print(f'  BLOCKED: {blocker}')
        if errors:
            raise ValueError('Preflight failed. Correct the errors before submitting.')
        if blockers:
            print('Configuration and input discovery checks passed. Submission blocked.')
            return 1
        print('Preflight passed with warnings. Review them before submitting.' if warnings else
              'Preflight passed: configuration and input file discovery. Ready to submit.')
        print('Record-level availability and equalization are checked during execution.')
        return
    if action!='inspect': check_requests(cfg)
    override=cfg.get('runtime',{}).get('schema_dir')
    try:
        directory=schema_directory(override)
    except ValueError:
        if action=='inspect' and not override and cfg.get('machine',{}).get('profile') and not os.getenv('VR_PLOT_INSPECT_BOOTSTRAPPED'):
            inspect_with_environment(cfg, all_files, available=available)
            return
        raise
    print(f'MET schema tables: {directory}')
    import importlib.util
    print('METcalcpy available:', importlib.util.find_spec('metcalcpy') is not None)
    if action=='inspect':
        for family in families:
            inspect_family(cfg,family,directory,all_files=all_files,available=available)
        return
    out=output_dir(cfg)
    if out.exists(): raise ValueError(f'Output exists: {out}; use a new name or explicit render of cached results')
    out.mkdir(parents=True)
    (out/'data').mkdir(); (out/'figures').mkdir()
    save_json(out/'resolved.json',cfg)
    from ush.plots.formatting.filenames import plot_filename, fingerprint
    entries=[]; provenance={}; used=set()
    # Reuse ingested rows within each family; avoid caching unrelated families.
    specs = list(requests(cfg))
    for family in families:
        started=perf_counter()
        raw,provenance[family]=load_family(cfg,family,directory,specs=specs)
        loaded=perf_counter()
        print(f'Preparing {family}: {len(raw):,} retained records (input scan {loaded-started:.1f}s)',flush=True)
        data=prepare(raw,copy=False)
        del raw
        prepared=perf_counter()
        rendering=0.
        for spec in specs:
            if spec['family']!=family: continue
            for result,meta in prepare_figures(data,cfg,spec):
                name=plot_filename(cfg,spec,meta,used)
                csv=out/'data'/f'{name}.csv'
                if csv.exists(): raise ValueError(f'Duplicate plot request: {name}')
                result.to_csv(csv,index=False)
                entries.append({'name':name,'spec':spec,'meta':meta,'fingerprint':fingerprint(spec,meta)})
                if action=='run':
                    from ush.plots.renderers import render
                    render_start=perf_counter()
                    render(result,cfg,spec,meta,out/'figures'/f'{name}.png')
                    rendering+=perf_counter()-render_start
        print(f'  {family} timings: scan {loaded-started:.1f}s; normalize {prepared-loaded:.1f}s; '
              f'aggregate/write {perf_counter()-prepared-rendering:.1f}s; render {rendering:.1f}s',flush=True)
        del data
    save_json(out/'manifest.json',{'schema_dir':str(directory),'inputs':provenance,'entries':entries,'aggregation_complete':True})
    print(f'SUCCESS: {len(entries)} plot-ready datasets'+(' and figures' if action=='run' else '')+f' in {out}')


def render_cached(directory, output, overrides=None):
    import pandas as pd
    from ush.plots.renderers import render
    directory=Path(directory); output=Path(output)
    cfg=json.loads((directory/'resolved.json').read_text())
    manifest=json.loads((directory/'manifest.json').read_text())
    from ush.plots.configuration import merge
    changes = yaml.safe_load(Path(overrides).read_text()) if overrides else {}
    if not isinstance(changes,dict) or set(changes)-{'appearance','styles','labels'}:
        raise ValueError('Cached rendering overrides support only appearance, styles and labels')
    cfg['styles']=merge(cfg['styles'],changes.get('styles',{}))
    for ident,label in changes.get('labels',{}).items():
        cfg['datasets'][ident].update(label=label, auto_shift_label=False)
    output.mkdir(parents=True,exist_ok=False)
    for entry in manifest['entries']:
        spec=entry['spec']
        spec['appearance']=merge(spec['appearance'],changes.get('appearance',{}))
        render(pd.read_csv(directory/'data'/f'{entry["name"]}.csv'),cfg,spec,entry['meta'],output/f'{entry["name"]}.png')
    save_json(output/'render_overrides.json',changes)
    print(f'SUCCESS: rendered {len(manifest["entries"])} cached datasets in {output}')


def inspect_with_environment(cfg, all_files, available=False):
    """Bootstrap the configured machine environment in a child shell only."""
    import tempfile
    machine_path=Path(cfg['machine']['profile'])
    machine=yaml.safe_load(machine_path.read_text())
    environment=machine.get('environment',{})
    setup=(machine_path.parent/environment['setup_script']).resolve()
    env=dict(os.environ, VR_EVS_STEP='plots', VR_PLOT_INSPECT_BOOTSTRAPPED='1',
             VR_EVS_ROOT=os.getenv('VERIF_REGIONAL_EVS_ROOT',str(ROOT/'evs')),
             VR_FIX_ROOT=os.path.expandvars(environment.get('fix_root','')))
    print('Loading MET from the configured machine environment for inspection...',flush=True)
    with tempfile.TemporaryDirectory(prefix='vr-inspect-') as tmp:
        request=Path(tmp)/'resolved.yaml'; request.write_text(yaml.safe_dump(cfg,sort_keys=False))
        log=Path(tmp)/'environment.log'
        command='set -eo pipefail; source "$1" >"$2" 2>&1; exec python -u "$3" inspect-resolved "$4" "$5" "$6"'
        result=subprocess.run(['bash','-c',command,'vr-inspect',str(setup),str(log),
                               str(ROOT/'scripts/plots/run.py'),str(request),str(int(all_files)),str(int(available))],env=env)
        if result.returncode:
            if log.exists():
                print('Machine environment output (last 15 lines):',file=sys.stderr)
                print('\n'.join(log.read_text(errors='replace').splitlines()[-15:]),file=sys.stderr)
            raise ValueError(f'Inspection in the machine environment failed ({result.returncode})')


def pbs_name(name):
    # Conservative 15-character name limit for PBS installations. Preserve
    # short experiment names; disambiguate long names with a compact digest.
    import hashlib
    safe=re.sub(r'[^A-Za-z0-9_-]','_',str(name))
    full='vrp_'+safe
    return full if len(full)<=15 else full[:10]+'_'+hashlib.sha256(full.encode()).hexdigest()[:4]


def pbs_settings(cfg):
    """Shared inexpensive PBS checks for preflight and submission."""
    if not cfg.get('machine',{}).get('profile'): raise ValueError('plot submit requires machine.profile')
    machine_path=Path(cfg['machine']['profile']); machine=yaml.safe_load(machine_path.read_text())
    if machine.get('scheduler')!='pbs': raise ValueError('Only PBS is supported')
    account=str(machine['account']); queue=str(machine['queue']); memory=str(machine['memory']); walltime=str(machine['walltime'])
    if not all(re.fullmatch(p,v) for p,v in [(r'[A-Za-z0-9_-]+',account),(r'[A-Za-z0-9_-]+',queue),(r'\d+(gb|mb)',memory.lower()),(r'\d{2}:\d{2}:\d{2}',walltime)]): raise ValueError('Invalid PBS settings')
    environment=machine.get('environment',{})
    setup=(machine_path.parent/environment['setup_script']).resolve()
    if not setup.is_file(): raise ValueError(f'Environment setup script not found: {setup}')
    return machine_path,machine,account,queue,memory,walltime,setup


def submit(cfg, config_path):
    check_requests(cfg, report=False)
    machine_path,machine,account,queue,memory,walltime,setup=pbs_settings(cfg)
    out=output_dir(cfg)
    jobs=out.parent/(out.name+'.submission')
    for existing in (out,jobs):
        if existing.exists():
            raise ValueError(f'Previous run exists: {existing}. Change name in the YAML to rerun safely (e.g. {cfg["name"]}_v2). Do not remove a directory belonging to an active job.')
    jobs.mkdir(parents=True,exist_ok=False)
    config=jobs/'resolved.yaml'; config.write_text(yaml.safe_dump(cfg,sort_keys=False))
    # Execute the immutable resolved request rather than a YAML the user may edit
    # while the job waits in the queue.
    environment=machine.get('environment',{})
    fix=os.path.expandvars(environment.get('fix_root','')); evs=os.getenv('VERIF_REGIONAL_EVS_ROOT',str(ROOT/'evs'))
    quote=shlex.quote
    job=jobs/'run.pbs'; log=jobs/'plot.log'
    if any(c.isspace() for c in str(log)): raise ValueError('PBS log path must not contain whitespace')
    job.write_text('\n'.join(['#!/usr/bin/env bash',f'#PBS -N {pbs_name(cfg["name"])}',f'#PBS -A {account}',f'#PBS -q {queue}',f'#PBS -l select=1:ncpus=1:ompthreads=1:mem={memory}',f'#PBS -l walltime={walltime}','#PBS -j oe',f'#PBS -o {log}','set -eo pipefail','export OMP_NUM_THREADS=1','export VR_EVS_STEP=plots',f'export VR_EVS_ROOT={quote(evs)}',f'export VR_FIX_ROOT={quote(fix)}',f'source {quote(str(setup))}',f'python -u {quote(str(ROOT/"scripts/plots/run.py"))} run-resolved {quote(str(config))}','']))
    p=subprocess.run(['qsub','-V',str(job)],text=True,capture_output=True)
    if p.returncode: raise ValueError(f'qsub failed ({p.returncode}): {p.stderr.strip()}')
    (jobs/'job_id.txt').write_text(p.stdout); print(f'Submitted {p.stdout.strip()}\nLog: {log}')


def main(argv=None):
    argv=list(sys.argv[1:] if argv is None else argv)
    if len(argv) in (3,4) and argv[0]=='inspect-resolved':
        try:
            run(yaml.safe_load(Path(argv[1]).read_text()),'inspect',all_files=argv[2]=='1',available=len(argv)==4 and argv[3]=='1'); return 0
        except (ValueError,KeyError,OSError,ImportError,TypeError) as exc:
            print(f'ERROR: {exc}',file=sys.stderr); return 1
    if len(argv)==2 and argv[0]=='run-resolved':
        try:
            run(yaml.safe_load(Path(argv[1]).read_text()),'run'); return 0
        except (ValueError,KeyError,OSError,ImportError,TypeError) as exc:
            print(f'ERROR: {exc}',file=sys.stderr); return 1
    parser=argparse.ArgumentParser(description='Generate regional verification plots from existing MET STAT files.',
        formatter_class=argparse.RawDescriptionHelpFormatter,epilog="""Discover settings and supported values (no input data needed):
  plot list settings       YAML keys and their purpose
  plot list variables      supported variable / observation / line-type combinations
  plot list metrics        metrics and supported line types
  plot list types          plot types and their independent dimensions
  plot list families       verification families
  plot describe severe     practical severe verification example
  plot describe fhrmean    explanation of a plot type

Check or run an experiment (target = YAML path):
  plot inspect REQUEST.yaml --available  inventory of fields in sampled files, ignoring record filters
  plot inspect REQUEST.yaml             sampled metadata matching your request (except thresholds)
  plot plan REQUEST.yaml                check settings and discover files (no STAT scan)
  plot resolve REQUEST.yaml             show inherited settings
  plot submit REQUEST.yaml              submit a PBS job
  plot run REQUEST.yaml                 execute locally in the MET environment
  plot aggregate REQUEST.yaml           create plot-ready CSVs only
  plot render RUN_DIRECTORY             redraw cached data; target is a completed run directory

Start with list settings and list variables, then inspect or plan.
See scripts/plots/README.md for examples.""")
    parser.add_argument('action',choices=['list','describe','resolve','plan','inspect','aggregate','run','render','submit'])
    parser.add_argument('target',nargs='?',help='List topic, plot type/family for describe, YAML path, or completed run directory for render'); parser.add_argument('--output',help='New directory for cached rendering'); parser.add_argument('--style-overrides',help='YAML with appearance, styles or labels for cached rendering')
    parser.add_argument('--all-files',action='store_true',help='For plot inspect: scan every file rather than sampling first/middle/last per dataset')
    parser.add_argument('--available',action='store_true',help='For inspect: show available field/level/observation/interpolation combinations in discovered files, ignoring record filters')
    args=parser.parse_args(argv)
    if args.available and args.action!='inspect': parser.error('--available is only for inspect')
    try:
        if args.action=='list':
            if args.target is None:
                print('Usage: plot list {types,metrics,families,variables,settings}\nStart with plot list settings or plot list variables. For examples: plot describe severe.'); return 0
            if args.target=='types':
                from ush.plots.plot_specs import DIMENSIONS
                for t in TYPES: print(f'{t:12} {DIMENSIONS[t]}')
            elif args.target=='metrics':
                from ush.plots.metrics import METRIC_TYPES
                for kind,metrics in METRIC_TYPES.items(): print(kind,', '.join(sorted(metrics)))
                from ush.plots.plot_specs import PAIRS
                print('Combined curves:', ', '.join(PAIRS))
                print('MCTC PTYPE: categorical metrics (one category vs rest)')
            elif args.target=='families': print('grid2obs  Point observations (METAR, RAOB, etc.)\nprecip    Accumulated precipitation (CCPA/MRMS)\nsnowfall  NOHRSC snowfall\nradar     MRMS reflectivity / echo tops\nsevere    Surrogate severe probability (LSR/PPF)')
            elif args.target=='settings':
                print("""Required request structure:
  name                    unique experiment name
  models                  model IDs or mapping of experiment IDs to settings
  dataset_defaults.root   STAT archive root (or per-model root/files)
  dates                   by: init or valid; start/end: 'YYYYMMDD'
  plotting                list of plot requests (legacy: plots)

Shared selection (under selection, or plotting[].overrides.selection):
  regions                 MET mask names, e.g. [CONUS]
  init_hours, valid_hours UTC hours, e.g. [0, 12]
  forecast_hours          list, inclusive range, or schedule keyed by init/valid hour
  levels, obs_levels      MET levels, e.g. [P500], [A24]
  obs_types               literal MET OBTYPE, e.g. [PPF]
  obs_variables           literal observation fields, e.g. [LSR_PPF]
  interp_methods          e.g. [BILIN], [NEAREST], [NBRHD_SQUARE]
  interp_points           MET INTERP_PNTS (number of grid points)
  neighborhood_widths     square neighborhood side width, e.g. [1, 17]
  thresholds              native forecast thresholds, e.g. ['ge0.05', '>=0.10']
  obs_thresholds          native observation thresholds
  coverage_thresholds     literal MET COV_THRESH, e.g. ['>=0.5']

Each plot:
  type, family, observation, variables, metrics (metrics optional for perfdiag/roc)
  line_type               optional explicit MET line type; inferred when omitted
  hour_axis               valid (default) or init for vhrmean
  verification_grid       optional grid label for filename
  neighborhood_units      gridpoints or km; km needs grid_spacing_km
  overrides               models, selection, dates, processing, appearance

Other settings: output.root, machine.profile, processing, appearance,
  runtime.schema_dir, presets, dataset_defaults, dataset_definitions.
  Model options include source (evs, verif_regional, custom), root, files, use_name, label, init_shift_hours.
  Vector wind: UGRD_VGRD (RAOB) or UGRD_VGRD10m (METAR), VL1L2.
  Use metrics: [BCRMSE_ME] for both curves in one figure.

Omitting a selection normally means all matching values, not a single value.
Use plot list variables/metrics/types/families for supported values;
plot describe severe for a concrete example; plot inspect REQUEST.yaml
--available for actual archive metadata even if your record filters are wrong.
See scripts/plots/README.md and parm/examples/plot_*.yaml.""")
            elif args.target=='variables':
                from ush.plots.configuration import DEFAULTS
                definitions = yaml.safe_load((DEFAULTS/'definitions.yaml').read_text())['variable_definitions']
                for case, kinds in definitions.items():
                    family, observation = case.split('_', 1)
                    if case == 'grid2obs_ptype': observation = 'metar (precipitation type)'
                    print(f'{family} / {observation}:')
                    for kind, variables in kinds.items():
                        print(f'  {kind}: {", ".join(sorted(variables))}')
                print('Vector wind: UGRD_VGRD / UGRD_VGRD10m use VL1L2 for BCRMSE_ME; scalar fields use SL1L2.')
                print('Severe: SSPF is a short alias for Prob_MXUPHL25_A24_geHWT. For FBIAS/CSI use observation: lsr, NBRCTC, NBRHD_SQUARE; see plot describe severe.')
            else: raise ValueError('plot list takes a topic, not a YAML path: types, metrics, families, variables, settings. For a YAML use plot plan or inspect.')
            return 0
        if not args.target:
            parser.error('describe needs a plot type or family (e.g. severe or fhrmean)' if args.action=='describe' else ('render needs a completed run directory' if args.action=='render' else f'{args.action} needs a request YAML path'))
        if args.action=='describe':
            if args.target=='severe':
                print("""Surrogate severe: probability threshold 0.05 = 5%, not raw UH.
plotting:
  - type: fhrmean
    family: severe
    observation: lsr   # NBRCTC verifies against PPF derived from reports
    variables: [SSPF]  # or Prob_MXUPHL25_A24_geHWT
    metrics: [FBIAS]
    line_type: NBRCTC
    interp_methods: [NBRHD_SQUARE]
    neighborhood_widths: [1]
    thresholds: ['>=0.05']
For FSS use NBRCNT; for ROC use PCT, NEAREST and LSR.
Use plot inspect REQUEST.yaml --available to see the actual headers."""); return 0
            if args.target in FAMILIES:
                print(f'{args.target}: see plot list variables for field/observation/line-type combinations, then plot inspect REQUEST.yaml --available for archive metadata. See parm/examples/plot_*.yaml.'); return 0
            if args.target not in TYPES: raise ValueError('describe expects a plot type or verification family, not a YAML path. Use plot plan REQUEST.yaml for configuration checks.')
            from ush.plots.plot_specs import DIMENSIONS
            print(f'{args.target}: independent dimension {DIMENSIONS[args.target]}; requires family, variables, and metrics (except perfdiag/roc). See parm/examples/plot_*.yaml for selections and overrides.')
            return 0
        if args.action=='render':
            render_cached(args.target,args.output or str(Path(args.target)/'rerendered'),args.style_overrides); return 0
        cfg=resolve(args.target)
        if args.action=='resolve': print(yaml.safe_dump(cfg,sort_keys=False))
        elif args.action=='submit': submit(cfg,args.target)
        else: return run(cfg,args.action,all_files=args.all_files,available=args.available) or 0
        return 0
    except (ValueError,KeyError,OSError,ImportError,TypeError) as exc:
        print(f'ERROR: {exc}',file=sys.stderr); return 1

if __name__=='__main__': raise SystemExit(main())
