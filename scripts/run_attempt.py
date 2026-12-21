#!/usr/bin/env python3
"""Run an isolated task and publish only validated final artifacts."""
from pathlib import Path
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ush import job_control as jc
from ush.stats.evs_dependencies import verify_staged_dependencies
from ush.reproducibility import verify_snapshot, verify_setup, verify_inputs


def has_stat_records(path):
    with path.open() as stream:
        return any(line.strip() and not line.lstrip().startswith('VERSION') for line in stream)


def publish_stats(info):
    work = Path(info['scratch'])
    out = Path(info['output'])
    task = jc.read_json(work/'manifest.json')
    stat_files = sorted(p for p in (work/'work').rglob('*.stat') if p.is_file())
    products = []
    if task.get('verification_case') == 'severe' and not task.get('severe_products'):
        products = sorted((work/'work/sspf').rglob('*.nc'))
        if not products:
            raise RuntimeError('No SSPF product to publish')
    elif not stat_files or not all(has_stat_records(p) for p in stat_files):
        raise RuntimeError('No STAT records (or header-only STAT output); refusing publication')
    # Preserve subdirectories only when basenames would collide.
    unique = len({p.name for p in stat_files}) == len(stat_files)
    stats = [(p, Path('stats')/(p.name if unique else p.relative_to(work/'work'))) for p in stat_files]
    prods = [(p, Path('products')/p.relative_to(work/'work/sspf')) for p in products]
    dest = jc.publish_generation(out, Path('stats')/info['model']/info['case']/info['attempt'], stats+prods)
    if stats:
        jc.link_output(out/'stats'/info['model']/info['case'], dest/'stats')
    if prods:
        jc.link_output(out/'products'/info['model']/info['case'], dest/'products')
    task.update(attempt=info['attempt'],
                published_stats=[str((dest/n).relative_to(out)) for _,n in stats],
                published_products=[str((dest/n).relative_to(out)) for _,n in prods],
                published_at=jc.now())
    runtime=work/'work/runtime.json'
    if runtime.is_file():
        task['runtime_versions']=jc.read_json(runtime)
    cache_log=work/'work/prepared_observations.jsonl'
    if cache_log.is_file():
        shutil.copy2(cache_log,Path(info['jobs'])/'attempts'/info['attempt']/'prepared_observations.jsonl')
    jc.atomic_json(Path(info['jobs'])/'attempts'/info['attempt']/'published_manifest.json', task)
    jc.atomic_json(Path(info['jobs'])/'manifest.json', task)
    print(f'Published {len(stats)} STAT files and {len(prods)} products in {out}')


def publish_plot(info):
    work = Path(info['scratch'])/'plot-result'
    out = Path(info['output'])
    manifest = jc.read_json(work/'manifest.json')
    if not manifest.get('aggregation_complete') or not manifest.get('entries'):
        raise RuntimeError('Aggregation did not complete')
    files = []
    for entry in manifest['entries']:
        name = entry['name']
        files.append((work/'data'/f'{name}.csv',Path('plot_data')/f'{name}.csv'))
        if info['action']=='run':
            files.append((work/'figures'/f'{name}.png',Path('plots')/f'{name}.png'))
    files.append((work/'resolved.json',Path('resolved.json')))
    dest = jc.publish_generation(out, Path('plot')/info['attempt'], files)
    jc.link_output(out/'plot_data', dest/'plot_data')
    if info['action']=='run':
        jc.link_output(out/'plots', dest/'plots')
    # An aggregate-only forced run must not leave old figures appearing current.
    elif (out/'plots').is_symlink():
        (out/'plots').unlink()
    manifest.update(attempt=info['attempt'], generation=str(dest.relative_to(out)),
                    rendered=info['action']=='run', published_at=jc.now())
    if info.get('source_snapshot'):
        manifest['source_snapshot']=info['source_snapshot']
    if info.get('machine_setup'):
        manifest['machine_setup']=info['machine_setup']
    if info.get('evs_dependency_record'):
        manifest['evs_dependency_record']=info['evs_dependency_record']
    jc.atomic_json(Path(info['jobs'])/'attempts'/info['attempt']/'published_manifest.json', manifest)
    jc.atomic_json(Path(info['jobs'])/'manifest.json', manifest)
    print(f'Published {len(manifest["entries"])} plot datasets in {out}')


def execute(info, callback=None):
    jobs = Path(info['jobs'])
    attempt = info['attempt']
    value = jc.start(jobs, attempt)
    try:
        if not Path(info['scratch']).is_dir():
            raise RuntimeError('Scratch directory is missing; submit again to create a new attempt')
        if info.get('source_snapshot'):
            verify_snapshot(info['source_snapshot'])
        verify_setup(info.get('machine_setup'))
        if callback is None:
            if info['kind'] == 'stats':
                task=jc.read_json(Path(info['scratch'])/'manifest.json')
                verify_staged_dependencies(task)
                verify_inputs(info['scratch'], task.get('staged_inputs', []))
            elif info.get('evs_dependency_record'):
                verify_staged_dependencies(info['evs_dependency_record'])
            subprocess.run(info['command'], check=True)
            # Refuse publication if live scientific dependencies changed
            # while the saved wrapper was running.
            if info['kind']=='stats':
                verify_staged_dependencies(task)
                from ush.reproducibility import verify_sources
                verify_sources(task.get('staged_inputs', []))
            elif info.get('evs_dependency_record'):
                verify_staged_dependencies(info['evs_dependency_record'])
            verify_setup(info.get('machine_setup'))
        else:
            callback()
        if info['kind']=='stats':
            publish_stats(info)
        else:
            publish_plot(info)
    except BaseException as error:
        jc.finish(jobs, attempt, False, str(error))
        print(f'ERROR: attempt {attempt} failed; scratch retained at {info["scratch"]}',file=sys.stderr)
        raise
    jc.finish(jobs, attempt, True)
    jc.clean_scratch(value, info['keep_on_success'])


if __name__ == '__main__':
    try:
        execute(jc.read_json(sys.argv[1]))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        sys.exit(1)
