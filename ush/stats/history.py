"""Observation requirements shared by offline planning and explicit HPSS fetch."""
import datetime as dt
import os
from pathlib import Path

from ush.stats.observation_prep import PREP, nearest_radar
from ush.stats.precip_tasks import ccpa_relative, mrms_relative, nonempty_file, resolve_buckets


def cache_root(cfg):
    if 'archive' not in cfg:
        return None
    opts = cfg['archive']
    if not isinstance(opts, dict) or set(opts) - {'root', 'cache', 'forecasts'}:
        raise ValueError('Set archive.root to an absolute private directory; optional: archive.forecasts')
    if 'root' in opts and 'cache' in opts:
        raise ValueError('Use archive.root or its legacy alias archive.cache, not both')
    root = opts.get('root', opts.get('cache'))
    if not isinstance(root, str):
        raise ValueError('Set archive.root to an absolute private directory')
    if type(opts.get('forecasts', False)) is not bool:
        raise ValueError('archive.forecasts must be true or false')
    path = Path(os.path.expandvars(root)).expanduser()
    if not path.is_absolute() or '$' in str(path) or path == Path('/'):
        raise ValueError('archive.root must be an absolute path with defined variables')
    path = path.resolve()
    if path.exists() and (not path.is_dir() or path.stat().st_uid != os.getuid()
                          or path.stat().st_mode & 0o077):
        raise ValueError(f'Choose a private cache owned by you (mode 700): {path}')
    return path


def metar_path(valid, source):
    if source == 'auto':
        source = 'nam' if valid < dt.datetime(2026, 7, 13) else 'rrfs'
    if source == 'nam':
        offset = (-valid.hour) % 6
        cycle = valid + dt.timedelta(hours=offset)
        return f'nam.{cycle:%Y%m%d}/nam.t{cycle:%H}z.prepbufr.tm{offset:02d}'
    if source != 'rrfs':
        raise ValueError('observations.metar_source must be auto, nam or rrfs')
    return f'rrfs.{valid:%Y%m%d}/rrfs.t{valid:%H}z.prepbufr.tm00'


def cache_defaults(cfg, paths):
    root = cache_root(cfg)
    if not root:
        return paths
    obs = cfg.setdefault('observations', {})
    obs.setdefault('ccpa_root', paths.get('ccpa_root', str(root / 'ccpa')))
    obs.setdefault('nohrsc_root', paths.get('nohrsc_root', str(root / 'dcom')))
    return dict(dict(raw_mrms_root=str(root / 'mrms'), raw_spc_root=str(root / 'dcom')), **paths)


def requirements(task, cfg):
    """Prefer existing complete local selections. Fill gaps only from this cache."""
    root = cache_root(cfg)
    if not root or task.get('severe_products') == []:
        return []
    obs = cfg.get('observations', {})
    family = task.get('verification_case', 'grid2obs')
    kind = task['obs_type']
    valid = dt.datetime.strptime(task['vdate'] + task['vhour'], '%Y%m%d%H')
    needs = []

    def need(product, rel, **kwargs):
        path = root / rel
        if kwargs or not nonempty_file(path):
            needs.append(dict(product=product, relative=str(rel), **kwargs))
        return path

    if family == 'grid2obs':
        if task['obs_file'] and nonempty_file(Path(task['obs_file'])):
            return []
        if any('Multiple obsproc' in msg for msg in task['obs_warnings']):
            raise ValueError(task['obs_warnings'][0])
        rel = task['obs_source_relative']
        path = need('prepbufr', Path('obsproc') / rel)
        task.update(obs_root=str(root / 'obsproc'), obs_file=str(path), obs_warnings=[])
    elif family == 'snowfall':
        for item in task['nohrsc_inputs']:
            if not nonempty_file(Path(item['source'])):
                item['source'] = str(need('dcom', Path('dcom') / item['relative']))
    elif family == 'precip':
        key = kind + '_inputs'
        if all(nonempty_file(Path(i['source'])) for i in task[key]):
            return []
        if kind == 'mrms' and obs.get('require_prepared'): return []
        if kind == 'mrms' and obs.get('mrms_layout') == 'evs':
            raise ValueError('HPSS supplies raw MRMS. Choose mrms_layout: auto or raw.')
        acc = task['accumulation']
        mode = obs.get(kind + '_source', 'auto')
        base = root / kind

        def relative(end, hours):
            if kind == 'ccpa':
                return ccpa_relative(end, hours)
            return mrms_relative(end, hours, 'raw', task['domain'])

        bucket, files = resolve_buckets(base, valid, acc, mode, relative)
        if not all(nonempty_file(p) for p, _ in files):
            if mode == 'auto':
                buckets = {1: [1], 3: [3, 1], 24: [24, 3, 1]}[acc]
                if kind == 'ccpa':
                    # The sampled archives contain 1/3/6 h HRAP files.
                    # Try a direct daily file if present, then complete
                    # three-hour buckets on aligned times, or hourly.
                    buckets = [b for b in buckets if b != 3 or valid.hour % 3 == 0]
            else:
                buckets = [mode if type(mode) is int else {'hourly': 1, '3hourly': 3, 'direct': acc}[mode]]
            alternatives = []
            for bucket in buckets:
                ends = [valid - dt.timedelta(hours=i) for i in range(acc-bucket, -1, -bucket)]
                alternatives.append([(base / relative(end, bucket), end) for end in ends])
            files = alternatives[0]
            bucket = buckets[0]
            if len(alternatives) > 1:
                need('buckets', files[0][0].relative_to(root), alternatives=[
                    [str(p.relative_to(root)) for p, _ in group] for group in alternatives])
            else:
                for path, _ in files:
                    need(kind, path.relative_to(root))
        task[key] = []
        task['obs_acc'] = bucket
        for path, end in files:
            staged = (f'atmos.{end:%Y%m%d}/ccpa/{path.name}' if kind == 'ccpa'
                      else mrms_relative(end, bucket, domain=task['domain']) + '.gz')
            task[key].append(dict(source=str(path), relative=staged))
    elif family == 'radar' and not obs.get('require_prepared'):
        domain = 'alaska' if task['domain'] == 'ak' else 'conus'
        for item in task['mrms_inputs']:
            if 'missing' not in item and nonempty_file(Path(item['source'])):
                continue
            var = item['variable']
            try:
                path = nearest_radar(root / 'mrms', domain, var, valid)
            except ValueError as exc:
                item['missing'] = str(exc)
                need('radar', 'mrms/' + domain, variable=var, valid=valid.isoformat())
            else:
                item.pop('missing', None)
                item.update(source=str(path), prepare='radar')
                task['required_evs_files'].append(f'{PREP}/radar/RegridDataPlane_obsMRMS_{var}.conf')
    elif family == 'severe' and not obs.get('require_prepared'):
        if not all(nonempty_file(Path(item['source'])) for item in task['spc_inputs']):
            date = task['accum_begin'][:8]
            rel = f'dcom/{date}/validation_data/weather/spc/spc_reports_{date}.csv'
            path = need('dcom', rel)
            for item in task['spc_inputs']:
                item.update(source=str(path), prepare='reports')
            for dep in ('ush/cam/read_ascii_storm.py',
                        f'{PREP}/severe/Point2Grid_obsSPC_PracticallyPerfect.conf'):
                if dep not in task['required_evs_files']:
                    task['required_evs_files'].append(dep)
    for issue in task.get('outlooks', []):
        if (family=='severe' and obs.get('require_prepared')) or obs.get('outlook_use_prepared') is True: continue
        if issue['masks'] or issue.get('archive'):
            continue
        day, date = issue['day'], issue['date']
        times = {1: ['1200'], 2: ['1730'], 3: ['0730', '0830']}[day]
        choices = [f'dcom/{date}/validation_data/weather/spc/day{day}otlk_{date}_{h}-shp.zip'
                   for h in times]
        found = [p for p in choices if nonempty_file(root / p)]
        if len(found) > 1:
            raise ValueError(f'Ambiguous cached outlooks: {found}')
        if not found:
            need('outlook', choices[0], choices=choices)
            continue
        issue['archive'] = str(root / found[0])
        for dep in ('ush/cam/evs_prep_spc_otlk.py', 'ush/cam/cam_util.py',
                    'ush/cam/string_template_substitution.py',
                    f'{PREP}/severe/GenVxMask_SPC_OTLK.conf'):
            if dep not in task['required_evs_files']:
                task['required_evs_files'].append(dep)
    return needs
