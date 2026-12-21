"""Small WCOSS2 lifecycle smoke test. Never submits jobs itself."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import yaml

ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
from ush import job_control as jc
from scripts.run_attempt import execute


def prepare(day, directory):
    directory.mkdir(parents=True,exist_ok=False)
    shared=dict(dates={'by':'init','start':day,'end':day},
                selection={'init_hours':[0],'forecast_hours':[6,12]},
                output={'root':str(directory/'output')},
                machine={'profile':str(ROOT/'parm/machines/wcoss2.yaml')},
                resources={'memory':'8gb','walltime':'00:20:00'},
                scratch={'root':str(directory/'scratch'),'keep_on_success':False})
    stats=dict(shared,name='stats_test',models=['rrfs'],verification={'grid2obs':{'metar':['TMP2m']}})
    plots=dict(shared,name='plot_test',models=['rrfs'],
               dataset_defaults={'source':'verif_regional','root':str(directory/'output/stats_test')},
               plotting=[dict(type='fhrmean',family='grid2obs',observation='metar',
                              variables=['TMP2m'],metrics=['RMSE'],thresholds=['NA'],obs_thresholds=['NA'],
                              interp_methods=['BILIN'])])
    for name,request in [('stats',stats),('plot',plots)]:
        path=directory/(name+'.yaml')
        path.write_text(yaml.safe_dump(request,sort_keys=False))
        print(path)
    print('Requests written. No jobs submitted.')


def fail(directory):
    """Test-only failure before MET runs; run normal submit to retry."""
    subprocess.run([sys.executable,str(ROOT/'drivers/driver.py'),'stats','write-job',str(directory/'stats.yaml')],check=True)
    files=sorted((directory/'output/stats_test/jobs').glob('*/*/attempts/*/attempt.json'))
    if len(files)!=2: raise RuntimeError('Expected two freshly staged attempts')
    info=jc.read_json(files[0])
    # Make a simulated partial file in private scratch. Never call MET or
    # contaminate public STAT output.
    def intentional():
        (Path(info['scratch'])/'work/test_partial.stat').write_text('VERSION\nTEST ONLY\n')
        raise RuntimeError('Intentional lifecycle smoke-test failure before MET')
    try:
        execute(info,callback=intentional)
    except RuntimeError as error:
        if str(error)!='Intentional lifecycle smoke-test failure before MET': raise
    if jc.state(Path(info['jobs']))!='failed':
        raise RuntimeError('Expected failed status')
    print('Expected failed attempt recorded. Submit stats.yaml normally to retry.')


def check(directory):
    root=directory/'output'
    stats=root/'stats_test/jobs'
    tasks=jc.read_json(stats/'tasks.json')
    if len(tasks)!=2: raise RuntimeError('Expected two verification tasks')
    for name in tasks:
        job=stats/name
        state=jc.state(job)
        if state!='completed': raise RuntimeError(f'{name}: {state}')
        m=jc.published(job)
        files=[root/'stats_test'/p for p in m['published_stats']]
        if not files or not all(p.is_file() and p.stat().st_size for p in files):
            raise RuntimeError(f'{name}: missing final STAT output')
        current=jc.status_record(job)
        if Path(current['scratch']).exists(): raise RuntimeError(f'{name}: successful scratch not removed')
        print(f'PASS: {name}, attempt {current["attempt"]}, {len(files)} STAT files')
    jobs=root/'plot_test/jobs'
    if jc.state(jobs)!='completed': raise RuntimeError(f'plot_test: {jc.state(jobs)}')
    manifest=jc.published(jobs)
    if not manifest['rendered'] or not manifest['entries']: raise RuntimeError('Plot rendering incomplete')
    for item in manifest['entries']:
        for folder,suffix in [('plots','.png'),('plot_data','.csv')]:
            path=root/'plot_test'/folder/(item['name']+suffix)
            if not path.is_file() or not path.stat().st_size: raise RuntimeError(f'Missing {path}')
    if Path(jc.status_record(jobs)['scratch']).exists(): raise RuntimeError('Successful plot scratch not removed')
    print(f'PASS: {len(manifest["entries"])} figures and plot-ready CSVs; successful scratch removed')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    commands=p.add_subparsers(dest='action',required=True)
    gen=commands.add_parser('prepare');gen.add_argument('date');gen.add_argument('directory',type=Path)
    for name in ('fail','check'):
        command=commands.add_parser(name);command.add_argument('directory',type=Path)
    a=p.parse_args()
    if a.action=='prepare': prepare(a.date,a.directory.resolve())
    elif a.action=='fail': fail(a.directory.resolve())
    else: check(a.directory.resolve())
