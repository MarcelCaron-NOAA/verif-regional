"""Write two small, repeatable WCOSS2 before/after benchmarks; do not submit."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
from compare_met_stats import files
from shlex import quote
import subprocess
import sys

import yaml


def compare(root, mode):
    if mode == 'plots':
        a, b = [root/name/'ptype' for name in ('before', 'after')]
        def manifest(path):
            p=path/'jobs/manifest.json'
            obj=json.loads((p if p.exists() else path/'manifest.json').read_text())
            return {key:obj[key] for key in ('schema_dir','inputs','entries','aggregation_complete')}
        if manifest(a) != manifest(b):
            raise RuntimeError('Plot manifests differ; check input discovery and metadata')
        def data(path):
            directory=path/'plot_data'
            return {p.name:p.read_bytes() for p in (directory if directory.exists() else path/'data').glob('*.csv')}
        before = data(a)
        if not before or before != data(b):
            raise RuntimeError('Missing or different plot-ready CSVs')
        print(f'PASS: {len(before)} exact plot-ready CSVs and identical manifests')
    else:
        def records(name):
            paths = sorted((root/'stats').glob(name+'_*'))
            managed=root/'stats'/name
            if managed.is_dir(): paths=[managed]
            if len(paths) != 1:
                raise RuntimeError(f'Expected one run for {name}, found {paths}')
            stats = files([paths[0]/'stats' if managed.is_dir() else paths[0]/'work'])
            rows = Counter(tuple(line.split()) for file in stats
                           for line in file.read_text().splitlines()
                           if line.strip() and line.split()[0] != 'VERSION')
            if not rows:
                raise RuntimeError(f'No STAT records for {name}')
            return rows, paths[0]
        original, _ = records('baseline')
        for name, hit in [('cold',False),('warm',True)]:
            rows, path = records(name)
            if rows != original:
                raise RuntimeError(f'{name}: {sum((original-rows).values())} missing, '
                                   f'{sum((rows-original).values())} extra or different STAT records')
            logs=list(path.glob('jobs/*/*/attempts/*/prepared_observations.jsonl')) or [path/'work/prepared_observations.jsonl']
            cache = [json.loads(line) for line in logs[-1].read_text().splitlines()]
            if len(cache) != 1 or cache[0]['reused'] is not hit:
                raise RuntimeError(f'Unexpected {name} cache result: {cache}')
            print(f'PASS: {name}, {sum(rows.values())} exact STAT records; cache reused={hit}')


def generate(args):
    repo = Path(__file__).resolve().parents[2]
    base = args.baseline.resolve()
    dest = args.directory.resolve()
    profile = repo/'parm/machines/wcoss2.yaml'
    machine = yaml.safe_load(profile.read_text())
    resources = machine.get('resources',machine)
    evs = repo/'evs'
    if not (base/'drivers/driver.py').is_file() or not (evs/'versions/run.ver').is_file():
        raise ValueError('Need baseline worktree and initialized EVS submodule in current repository')
    dest.mkdir(parents=True,exist_ok=False,mode=0o700)
    old_profile=dest/'baseline_machine.yaml'
    old_machine=dict(machine, **resources)
    old_machine.pop('resources',None)
    old_machine['environment']=dict(machine['environment'],setup_script=str((profile.parent/machine['environment']['setup_script']).resolve()))
    old_profile.write_text(yaml.safe_dump(old_machine))
    def q(path): return quote(str(path))
    def write(name, cfg):
        out = dest/(name+'.yaml')
        out.write_text(yaml.safe_dump(cfg,sort_keys=False))
        return out
    def pbs(mode, body):
        job = dest/(mode+'.pbs')
        job.write_text('\n'.join([
            '#!/usr/bin/env bash', f'#PBS -N vr_eff_{mode}',f'#PBS -A {resources["account"]}',
            f'#PBS -q {resources["queue"]}',f'#PBS -l select=1:ncpus=1:ompthreads=1:mem={resources["memory"]}',
            f'#PBS -l walltime={resources["walltime"]}', '#PBS -j oe',f'#PBS -o {dest/mode}.log',
            'set -eo pipefail','export OMP_NUM_THREADS=1', *body,
            f'python {q(Path(__file__).resolve())} compare {q(dest)} {mode}', ''
        ]))
        job.chmod(0o750)
        return job
    fmt = "'BENCHMARK %e seconds; peak RSS %M KiB; user %U seconds; system %S seconds'"
    body = ['export VR_EVS_STEP=plots',f'export VR_EVS_ROOT={q(evs)}',
            f'export VR_FIX_ROOT={q(os.path.expandvars(machine["environment"]["fix_root"]))}',
            f'source {q(profile.parent/machine["environment"]["setup_script"])}']
    plot_order = [('before',base),('after',repo)]
    if args.reverse_plots:
        plot_order.reverse()
    for name, tree in plot_order:
        cfg = dict(name='ptype',dataset_defaults=dict(source='evs',root=args.stat_root),
                   models=['rrfs','rrfsmem1','rrfsmem2','rrfsmem3','rrfsmem4','rrfsmem5','hrrr'],
                   dates=dict(by='init',start=args.start,end=args.end),
                   selection=dict(regions=['CONUS'],init_hours=[0],
                                  forecast_hours=dict(start=3,end=48,step=3)),
                   plots=[dict(type='perfdiag',family='grid2obs',observation='metar',
                               variables=['PTYPE'],interp_methods=['BILIN'])],
                   output=dict(root=str(dest/name)),machine=dict(profile=str(old_profile if tree==base else profile)))
        path = write('plot_'+name,cfg)
        subprocess.run([sys.executable,str(tree/'drivers/driver.py'),'plot','plan',str(path)],check=True)
        body.extend([f'echo "========== PLOT {name} =========="',
                     f'/usr/bin/time -f {fmt} python -u {q(tree/"drivers/driver.py")} plot aggregate {q(path)}'])
    plot_job = pbs('plots',body)
    body = []
    for name, tree in [('baseline',base),('cold',repo),('warm',repo)]:
        cfg = dict(experiment=dict(name=name,model='rrfs',domain='conus',init_date=args.init,
                                   cycle=0,forecast_hour=12),
                   verification=dict(grid2obs=dict(observations=['metar'],variables=['TMP2m','DPT2m'])),
                   input=dict(root=machine['paths']['forecast_roots']['rrfs']),observations=dict(root='auto'),
                   output=dict(root=str(dest/'stats')),machine=dict(profile=str(old_profile if tree==base else profile)))
        if name!='baseline':
            cfg['observations']['prepared_cache'] = str(dest/'prepared')
        path = write('stats_'+name,cfg)
        subprocess.run([sys.executable,str(tree/'drivers/driver.py'),'write-job',str(path),
                        '--evs-root',str(evs)],check=True)
        jobs = sorted((dest/'stats').glob(name+'_*'+'/jobs/run.pbs')) + sorted((dest/'stats'/name).glob('jobs/*/*/attempts/*/run.pbs'))
        if len(jobs)!=1:
            raise RuntimeError(f'Expected one staged job for {name}, found {jobs}')
        body.extend([f'echo "========== STATS {name} =========="',
                     f'/usr/bin/time -f {fmt} bash {q(jobs[0])}'])
    stats_job = pbs('stats',body)
    print('\nBoth benchmark jobs written. Submit only after all preflights passed:')
    print(f'qsub -V {q(plot_job)}\nqsub -V {q(stats_job)}')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest='action',required=True)
    gen = commands.add_parser('prepare')
    gen.add_argument('baseline',type=Path)
    gen.add_argument('directory',type=Path)
    gen.add_argument('--start',default='20261116')
    gen.add_argument('--end',default='20261209')
    gen.add_argument('--init',default='20261215')
    gen.add_argument('--reverse-plots',action='store_true',help='Run the new plot code first to check run-order effects')
    gen.add_argument('--stat-root',default='/lfs/h1/ops/prod/com/evs/v2.0/stats/cam')
    check = commands.add_parser('compare')
    check.add_argument('directory',type=Path)
    check.add_argument('mode',choices=['plots','stats'])
    args = p.parse_args()
    if args.action=='prepare':
        generate(args)
    else:
        compare(args.directory.resolve(),args.mode)
