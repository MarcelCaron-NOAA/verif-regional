"""Generate small requests for the exact HPSS archive samples reviewed in Batch B."""
import argparse
from pathlib import Path

import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='New private test directory')
    args = parser.parse_args()
    dest = args.directory.resolve()
    dest.mkdir(parents=True, exist_ok=False, mode=0o700)
    repo = Path(__file__).resolve().parents[2]
    historical = '20240506'
    recent = '20261209'
    retrospective = '/lfs/h3/emc/lam/noscrub/emc.lam/ptmp/com/rrfs/v1.0'
    # These roots are deliberately absent: test archive access without EVS prep
    # or operational observation data. Forecast roots remain unchanged.
    unavailable = dest / 'unavailable'
    obs = dict(root=str(unavailable), ccpa_root=str(unavailable),
               nohrsc_root=str(unavailable), use_evs_prep=False,
               raw_mrms_root=str(unavailable), raw_spc_root=str(unavailable))
    cases = [
        ('ccpa', historical, 12, 'conus',
         {'precip': {'ccpa': {'accumulations': [3], 'statistics': ['categorical']}}}),
        ('nam', historical, 9, 'conus',
         {'grid2obs': {'observations': ['metar'], 'variables': ['TMP2m']}}),
        ('raob', historical, 12, 'conus',
         {'grid2obs': {'observations': ['raob'], 'variables': ['TMP', 'HGT']}}),
        ('rrfs_metar', recent, 3, 'conus',
         {'grid2obs': {'observations': ['metar'], 'variables': ['TMP2m']}}),
        ('mrms_ak', recent, 12, 'ak',
         {'precip': {'mrms': {'accumulations': [3], 'statistics': ['categorical']}}}),
        ('radar_ak', recent, 12, 'ak',
         {'radar': {'mrms': {'variables': ['REFC']}}}),
        ('snowfall', recent, 12, 'conus',
         {'snowfall': {'nohrsc': {'variables': ['ASNOW'], 'accumulations': [6],
                                  'statistics': ['categorical']}}}),
    ]
    for name, date, fhr, domain, verification in cases:
        config = dict(experiment=dict(name='history_' + name, domain=domain,
                                      init_date=date, cycle=0, forecast_hour=fhr),
                      model=dict(id='rrfs', verification_profile='rrfs'),
                      input=dict(root=retrospective if date == historical else
                                 '/lfs/h1/ops/prod/com/rrfs/v1.0'),
                      observations=obs, verification=verification,
                      archive=dict(root=str(dest / 'cache')),
                      output=dict(root=str(dest / 'output')),
                      machine=dict(profile=str(repo / 'parm/machines/wcoss2.yaml')))
        path = dest / (name + '.yaml')
        path.write_text(yaml.safe_dump(config, sort_keys=False))
        print(path)
    print('Requests written. No downloads or jobs submitted.')


if __name__ == '__main__':
    main()
