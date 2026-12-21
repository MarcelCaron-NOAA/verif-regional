"""Resolve only the observation products of the requested gridded task."""
import datetime as dt
from pathlib import Path

from ush.stats.precip_tasks import expanded_path, nonempty_file

PREP = 'parm/metplus_config/prep/cam'


def apply_defaults(cfg, paths):
    verification = cfg['verification']
    if verification.get('severe') == {'prepare_only': True}:
        return
    if not ('radar' in verification or 'severe' in verification
            or 'mrms' in (verification.get('precip') or {})):
        return
    obs = cfg.setdefault('observations', {})
    if not isinstance(obs, dict):
        raise ValueError('observations must be a mapping')
    if type(obs.get('use_evs_prep', True)) is not bool:
        raise ValueError('observations.use_evs_prep must be true or false')
    key = 'spc_root' if 'severe' in verification else 'mrms_root'
    raw = 'raw_' + key
    # Existing configs use mrms_root for both layouts. An explicit raw
    # selection with that key always wins over a machine default.
    bypass = not obs.get('use_evs_prep', True) or (
        'precip' in verification and obs.get('mrms_layout') == 'raw')
    for name in ('raw_mrms_root', 'raw_spc_root'):
        if name in paths:
            if name == raw and key in obs and (
                    ('precip' in verification and obs.get('mrms_layout') == 'raw')
                    or (bypass and obs[key] != paths.get('evs_prep_root'))):
                obs.setdefault(name, obs[key])
            else:
                obs.setdefault(name, paths[name])
    if raw not in obs and bypass and key in obs:
        obs[raw] = obs[key]
    root = obs.get('evs_prep_root', paths.get('evs_prep_root'))
    if root: obs.setdefault('evs_prep_root',root)
    if bypass:
        obs[key] = obs.get(raw)
    elif obs.get('evs_prep_root') and key not in obs:
        obs[key] = root
    if key not in obs:
        obs[key] = root or obs.get(raw)
    if obs.get('require_prepared') and not (root or obs.get(key) and obs[key]!=obs.get(raw)):
        raise ValueError(f'Set observations.{key.split("_")[0]}.prepared_root for use_prepared: true')
    if not obs[key] or (bypass and not obs.get(raw)):
        raise ValueError(f'Set observations.{raw} for raw observation processing')


def nearest_radar(root, domain, var, valid):
    """EVS 15-minute window, earlier on ties. Limit search to requested field."""
    folder, prefix = (('EchoTop', 'EchoTop_18') if var == 'RETOP' else
                      ('MergedReflectivityQCComposite', 'MergedReflectivityQCComposite'))
    base = root / domain / folder
    name = prefix + '_00.50_'
    candidates = []
    hours = {(valid + dt.timedelta(minutes=m)).strftime('%Y%m%d-%H') for m in (-15, 15)}
    for hour in hours:
        for path in base.glob(name + hour + '????.grib2.gz'):
            try:
                stamp = dt.datetime.strptime(path.name[len(name):-9], '%Y%m%d-%H%M%S')
            except ValueError:
                continue
            distance = abs((stamp - valid).total_seconds())
            if distance <= 900 and nonempty_file(path):
                candidates.append((distance, stamp, path))
    if candidates:
        return min(candidates)[2]
    raise ValueError(f'{var}: no nonempty MRMS file within 15 minutes of {valid} UTC in {base}')


def outlooks(task, obs, valid, use_prep):
    """Mirror evs_cam_stats_check_otlk issuance dates, including the 12Z boundary."""
    grid = 'G211' if task['verification_case'] == 'severe' else 'G227'
    prepared = Path(task['spcotlk_root'])
    raw = expanded_path(obs['raw_spc_root']) if obs.get('raw_spc_root') else None
    mode = obs.get('outlook_use_prepared')
    if mode is not None: use_prep=mode is not False
    if (task['verification_case']=='severe' and obs.get('require_prepared')) or mode is True: raw=None
    task['spcotlk_root'] = str(Path(task['run_dir']) / 'input/outlooks')
    task['outlooks'] = []
    for day in (1, 2, 3):
        date = (valid - dt.timedelta(days=day - int(valid.hour > 12))).strftime('%Y%m%d')
        relative = f'atmos.{date}/spc_otlk'
        files = []
        if use_prep:
            files = sorted(str(p) for p in (prepared / relative).glob(
                f'spc_otlk.day{day}_*.{grid}.nc') if nonempty_file(p))
        item = dict(date=date, day=day, grid=grid, relative=relative, masks=files)
        if not files and raw:
            directory = raw / date / 'validation_data/weather/spc'
            hours = {1: ('1200',), 2: ('1730',), 3: ('0730', '0830')}[day]
            choices = [directory / f'day{day}otlk_{date}_{hour}-shp.zip' for hour in hours]
            found = [str(p) for p in choices if nonempty_file(p)]
            if len(found) > 1:
                raise ValueError(f'Ambiguous SPC outlooks: {found}')
            if found:
                item['archive'] = found[0]
        task['outlooks'].append(item)
    if any('archive' in i for i in task['outlooks']):
        task['required_evs_files'].extend(['ush/cam/evs_prep_spc_otlk.py',
                                           'ush/cam/cam_util.py',
                                           'ush/cam/string_template_substitution.py',
                                           f'{PREP}/severe/GenVxMask_SPC_OTLK.conf'])


def resolve_task(task, obs):
    family = task['verification_case']
    if family == 'severe' and not task['severe_products']:
        return
    if family not in ('radar', 'severe'):
        return
    valid = dt.datetime.strptime(task['vdate'] + task['vhour'], '%Y%m%d%H')
    use = obs.get('use_evs_prep', True)
    items = task[task['obs_type'] + '_inputs']
    if family == 'radar':
        for item in items:
            if use and nonempty_file(Path(item['source'])):
                continue
            if obs.get('require_prepared'): continue
            if not obs.get('raw_mrms_root'):
                if not use:
                    raise ValueError('Set observations.raw_mrms_root')
                continue
            domain = 'conus' if task['domain'] == 'conus' else 'alaska'
            var = item['variable']
            try:
                path = nearest_radar(expanded_path(obs['raw_mrms_root']), domain, var, valid)
            except ValueError as exc:
                item['missing'] = str(exc)
                continue
            item.update(source=str(path), prepare='radar')
            task['required_evs_files'].append(f'{PREP}/radar/RegridDataPlane_obsMRMS_{var}.conf')
    elif not use or not all(nonempty_file(Path(i['source'])) for i in items):
        if obs.get('raw_spc_root') and not obs.get('require_prepared'):
            date = task['accum_begin'][:8]
            path = expanded_path(obs['raw_spc_root']) / date / 'validation_data/weather/spc' / (
                f'spc_reports_{date}.csv')
            for item in items:
                item.update(source=str(path), prepare='reports')
            task['required_evs_files'].extend(['ush/cam/read_ascii_storm.py',
                                               f'{PREP}/severe/Point2Grid_obsSPC_PracticallyPerfect.conf'])
        elif not use:
            raise ValueError('Set observations.raw_spc_root')
    if task['domain'] == 'conus':
        outlooks(task, obs, valid, use)


def show_outlooks(task):
    for item in task.get('outlooks', []):
        source = (f"{len(item['masks'])} prepared masks" if item['masks'] else
                  item.get('archive', 'unavailable; omitting this optional outlook'))
        print(f"  SPC day {item['day']} ({item['date']}): {source}")
