"""Plan EVS deterministic CAM radar verification using prepared MRMS data."""
import datetime as dt
import re
from pathlib import Path

from ush.model_profiles import get_staging_template, validate_member
from ush.stats.precip_tasks import expanded_path, nonempty_file, stage_precip_task

# Domain/product mapping from EVS evs_cam_stats_radar.sh and its parent.
DOMAIN_SETTINGS = {'conus': ('conus', 'G227'), 'ak': ('alaska', 'G091')}
PRODUCTS = {'REFC': 'MergedReflectivityQCComposite', 'RETOP': 'EchoTop18'}
MASK_HELPER = 'ush/cam/evs_cam_stats_check_otlk.py'
CONFIG_DIR = 'parm/metplus_config/stats/cam/radar'


def radar_request(cfg):
    verification = cfg.get('verification')
    if not isinstance(verification, dict) or set(verification) != {'radar'}:
        raise ValueError('Select only verification.radar')
    radar = verification['radar']
    if not isinstance(radar, dict) or set(radar) != {'mrms'}:
        raise ValueError('Expected verification.radar.mrms')
    options = radar['mrms']
    if not isinstance(options, dict) or set(options) != {'variables'}:
        raise ValueError('radar.mrms requires variables; EVS determines radar statistics')
    variables = options['variables']
    if (not isinstance(variables, list) or not variables
            or any(type(v) is not str or v not in PRODUCTS for v in variables)
            or len(variables) != len(set(variables))):
        raise ValueError('radar.mrms.variables must contain distinct REFC and/or RETOP')
    # One task per initialization/lead, all requested variables within it.
    return [(tuple(variables),)]


def radar_forecast_template(profile, domain):
    if profile == 'hrrr':
        template = get_staging_template(profile, 'raob', 0)
        if domain == 'ak':
            template = template.replace('/conus/', '/alaska/').replace('.grib2', '.ak.grib2')
    else:
        template = get_staging_template(profile)
        if domain == 'ak':
            template = template.replace('.conus.grib2', '.ak.grib2')
    return template


def radar_obs_relative(valid, domain, variable):
    directory, grid = DOMAIN_SETTINGS[domain]
    return (f'atmos.{valid:%Y%m%d}/mrms/{directory}/'
            f'{PRODUCTS[variable]}_00.50_{valid:%Y%m%d-%H}0000.{grid}.nc')


def build_radar_task(cfg, init_date, cycle, fhr, evs_root, variables):
    if (tuple(variables),) not in radar_request(cfg):
        raise ValueError('Unrequested radar variables')
    experiment, model = cfg['experiment'], cfg['model']
    profile, model_id = model['verification_profile'], model['id']
    domain = experiment['domain']
    if profile not in ('rrfs', 'hrrr', 'rrfsmem') or domain not in DOMAIN_SETTINGS:
        raise ValueError('Radar supports CONUS and Alaska RRFS, HRRR and REFS members')
    if domain == 'ak' and tuple(variables) != ('REFC',):
        raise ValueError('EVS Alaska radar verification supports only REFC')
    member = validate_member(profile, model.get('member'))
    if not isinstance(model_id, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', model_id):
        raise ValueError('Invalid model.id')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', experiment['name']):
        raise ValueError('Invalid experiment.name')
    init = dt.datetime.strptime(f'{init_date}{int(cycle):02d}', '%Y%m%d%H')
    fhr = int(fhr)
    if not 0 <= fhr <= {'rrfs': 84, 'hrrr': 48, 'rrfsmem': 60}[profile]:
        raise ValueError('Forecast lead outside EVS radar profile range')
    valid = init + dt.timedelta(hours=fhr)
    inputs = cfg['input']
    staging = radar_forecast_template(profile, domain)
    templates = inputs.get('templates', {})
    if not isinstance(templates, dict) or ('template' in inputs and 'templates' in inputs):
        raise ValueError('Use input.template or input.templates (a mapping), not both')
    product = 'pressure' if profile == 'hrrr' else 'surface'
    template = inputs.get('template', templates.get(product, staging))
    fields = dict(init_date=init.strftime('%Y%m%d'), cycle=init.strftime('%H'),
                  fhr=fhr, member=member, valid_date=valid.strftime('%Y%m%d'),
                  valid_hour=valid.strftime('%H'))
    forecasts = [{'lead': fhr,
                  'source': str(expanded_path(inputs['root']) / template.format(**fields)),
                  'relative': staging.format(**fields)}]
    obs = cfg.get('observations', {})
    if 'mrms_root' not in obs:
        raise ValueError('Set observations.mrms_root to the EVS-prepared radar input root')
    root = expanded_path(obs['mrms_root'])
    observations = []
    for var in variables:
        relative = radar_obs_relative(valid, domain, var)
        observations.append({'variable': var, 'source': str(root / relative), 'relative': relative})
    case = f"{experiment['name']}_{init:%Y%m%d%H}_f{fhr:03d}_radar_mrms_{domain}"
    required = ['parm/metplus_config/machine.conf', 'ush/cam/evs_cam_stats_radar.sh']
    if domain == 'conus':
        required.append(MASK_HELPER)
    required.extend(f'{CONFIG_DIR}/GridStat_fcstCAM_obsMRMS_{var}.conf' for var in variables)
    return dict(verification_case='radar', experiment=experiment['name'], model=profile,
                forecast_id=model_id, member=member, domain=domain,
                init_date=init.strftime('%Y%m%d'), cycle=init.strftime('%H'), fhr=fhr,
                vdate=valid.strftime('%Y%m%d'), vhour=valid.strftime('%H'),
                obs_type='mrms', statistic='neighborhood', variables=list(variables),
                forecast_inputs=forecasts, mrms_inputs=observations,
                spcotlk_root=str(expanded_path(obs.get('spcotlk_root', root))) if domain == 'conus' else None,
                run_dir=str(expanded_path(cfg['output']['root']) / case),
                evs_root=str(expanded_path(evs_root)), required_evs_files=required)


def show_radar_plan(task):
    _, grid = DOMAIN_SETTINGS[task['domain']]
    print(f"Case:    {task['experiment']}")
    print(f"Model:   {task['forecast_id']} (EVS profile: {task['model']})")
    print(f"Verify:  {task['domain'].upper()} MRMS {', '.join(task['variables'])} (EVS neighborhood)")
    print(f"Valid:   {task['vdate']} {task['vhour']}Z")
    print(f'Grid:    {grid}')
    problems = []
    for label, inputs in [('Forecast', task['forecast_inputs']), ('Prepared MRMS', task['mrms_inputs'])]:
        for item in inputs:
            path = Path(item['source'])
            print(f'  {label}: {path}')
            if not nonempty_file(path):
                problems.append(f'{label} missing/empty: {path}')
    if task['spcotlk_root'] is not None:
        root = Path(task['spcotlk_root'])
        print(f'SPC outlook masks (EVS selects available masks): {root}')
        if not root.is_dir():
            problems.append(f'Missing SPC outlook root: {root}')
    fix = Path(task.get('fix_root', ''))
    masks = ([f'Bukovsky_{grid}_{region}.nc' for region in
              ('CONUS', 'CONUS_East', 'CONUS_West', 'CONUS_Central', 'CONUS_South')]
             if task['domain'] == 'conus' else [f'Alaska_{grid}.nc'])
    for name in masks:
        path = fix / 'masks' / name
        if not nonempty_file(path):
            problems.append(f'Missing EVS fixed mask: {path}')
    for relative in task['required_evs_files']:
        path = Path(task['evs_root']) / relative
        if not path.is_file():
            problems.append(f'Missing EVS dependency: {path}')
    print(f"Output:  {task['run_dir']}")
    print('Runtime: Not checked during planning')
    if problems:
        print('\nPreflight issues:')
        for problem in problems:
            print(f'  - {problem}')
    else:
        print('\nPreflight: Passed. No blocking input issues found.')
    return problems


stage_radar_task = stage_precip_task
