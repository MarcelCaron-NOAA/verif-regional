"""Generate a minimal case from each confirmed forecast archive tier."""
import argparse
from pathlib import Path
import yaml


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path)
    p.add_argument('cache', type=Path, help='Existing private historical data cache')
    args = p.parse_args()
    dest = args.directory.resolve()
    dest.mkdir(parents=True, exist_ok=False, mode=0o700)
    repo = Path(__file__).resolve().parents[2]
    for name, date, profile, member, product in (
        ('refs', '20261126', 'rrfsmem', 1, 'surface'),
        ('hrrr', '20261209', 'hrrr', None, 'pressure'),
        ('rap', '20261209', 'rap', None, 'awip32'),
    ):
        cfg = dict(experiment=dict(name='history_' + name, domain='conus',
                                   init_date=date, cycle=0, forecast_hour=3),
                   model=dict(id='rrfsmem1' if member else profile, verification_profile=profile),
                   input=dict(root='archive'),
                   archive=dict(root=str(args.cache.resolve()), forecasts=True),
                   machine=dict(profile=str(repo / 'parm/machines/wcoss2.yaml')))
        if member:
            # Exercise the existing statistics planner with a real archived
            # REFS member surface forecast and corresponding RRFS PrepBUFR.
            cfg['model']['member'] = member
            cfg['verification'] = {'grid2obs': {'observations': ['metar'], 'variables': ['TMP2m']}}
            cfg['observations'] = {'root': str(dest / 'no_local_obs')}
            cfg['output'] = {'root': str(dest / 'output')}
        else:
            # Only retrieve the known archive product, not an incompatible
            # surface forecast or an unsupported RAP statistics profile.
            cfg['input']['products'] = [product]
        out = dest / (name + '.yaml')
        out.write_text(yaml.safe_dump(cfg, sort_keys=False))
        print(out)


if __name__ == '__main__':
    main()
