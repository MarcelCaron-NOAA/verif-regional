"""Write and plan small RRFS cases. Does not submit jobs or change the checkout."""
import argparse
import datetime as dt
from pathlib import Path
import subprocess
import sys

import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('init', help='YYYYMMDD for 00Z F012 radar and precip')
    parser.add_argument('directory', type=Path, help='New directory for YAMLs and outputs')
    parser.add_argument('--reports', help='YYYYMMDD for severe 12Z init, F024')
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    dest = args.directory.resolve()
    for date in (args.init, args.reports or args.init):
        dt.datetime.strptime(date, '%Y%m%d')
    dest.mkdir(parents=True, exist_ok=False)
    cases = []
    for domain in ('ak', 'hi', 'pr'):
        for mode in ('auto', 'raw'):
            cases.append((f'precip_{domain}_{mode}', domain,
                          {'precip': {'mrms': {'accumulations': [3],
                                               'statistics': ['categorical']}}}, mode))
    for domain in ('conus', 'ak'):
        for mode in ('auto', 'raw'):
            fields = ['REFC', 'RETOP'] if domain == 'conus' else ['REFC']
            cases.append((f'radar_{domain}_{mode}', domain,
                          {'radar': {'mrms': {'variables': fields}}}, mode))
    cases.append(('sspf_only', 'conus', {'severe': {'prepare_only': True}}, 'only'))
    if args.reports:
        for mode in ('auto', 'raw'):
            cases.append(('severe_' + mode, 'conus',
                          {'severe': {'spc': {'products': ['lsr', 'ppf']}}}, mode))
    failures = []
    for name, domain, verification, mode in cases:
        severe = 'severe' in verification
        init = args.reports if severe and mode != 'only' else args.init
        config = dict(experiment=dict(name=name, domain=domain, init_date=init,
                                      cycle=12 if severe else 0, forecast_hour=24 if severe else 12),
                      model=dict(id='rrfs', verification_profile='rrfs'),
                      input=dict(root='/lfs/h1/ops/prod/com/rrfs/v1.0'),
                      verification=verification, output=dict(root=str(dest / 'output')),
                      machine=dict(profile=str(repo / 'parm/machines/wcoss2.yaml')))
        if mode == 'raw':
            config['observations'] = dict(use_evs_prep=False)
        path = dest / (name + '.yaml')
        path.write_text(yaml.safe_dump(config, sort_keys=False))
        result = subprocess.run([sys.executable, str(repo / 'drivers/driver.py'), 'plan', str(path)],
                                cwd=str(repo), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True)
        log = path.with_suffix('.plan')
        log.write_text(result.stdout)
        if result.returncode:
            failures.append(name)
        print(f'{"CHECK" if result.returncode else "PASS ":5}  {log}', flush=True)
    print(f'{len(cases)-len(failures)}/{len(cases)} plans passed. No jobs submitted.')
    return int(bool(failures))


if __name__ == '__main__':
    sys.exit(main())
