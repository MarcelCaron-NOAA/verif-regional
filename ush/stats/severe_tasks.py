"""Plan EVS CONUS deterministic/member surrogate severe verification."""
import datetime as dt
import re
from pathlib import Path

from ush.stats.evs_dependencies import environment_issues, missing_dependencies
from ush.model_profiles import get_staging_template, validate_member
from ush.stats.observation_prep import show_outlooks
from ush.stats.precip_tasks import expanded_path, nonempty_file, stage_precip_task

PREP_DIR = 'parm/metplus_config/prep/cam/severe'
STATS_DIR = 'parm/metplus_config/stats/cam/severe'
MASK_HELPER = 'ush/cam/evs_cam_stats_check_otlk.py'
# Upstream exevs_prep_*_severe.sh defines the allowed windows.
MAX_LEAD = {'rrfs': 84, 'hrrr': 48, 'rrfsmem': 60}
OBS_PRODUCTS = ('lsr', 'ppf')


def severe_request(cfg):
    verification = cfg.get('verification')
    if not isinstance(verification, dict) or set(verification) != {'severe'}:
        raise ValueError('Select only verification.severe')
    severe = verification['severe']
    if isinstance(severe, dict) and set(severe) == {'prepare_only'} and severe['prepare_only'] is True:
        return [((),)]
    if not isinstance(severe, dict) or set(severe) != {'spc'}:
        raise ValueError('Expected verification.severe.spc')
    options = severe['spc']
    if not isinstance(options, dict) or set(options) != {'products'}:
        raise ValueError('severe.spc requires products: [lsr, ppf]')
    products = options['products']
    if (not isinstance(products, list) or not products
            or any(type(p) is not str or p not in OBS_PRODUCTS for p in products)
            or len(products) != len(set(products))):
        raise ValueError('severe.spc.products must contain distinct lsr and/or ppf')
    return [(tuple(products),)]


def severe_met_template(profile, member):
    """METplus time template for the private, canonical staged GRIB layout."""
    if profile == 'hrrr':
        return 'hrrr.{init?fmt=%Y%m%d}/conus/hrrr.t{init?fmt=%2H}z.wrfprsf{lead?fmt=%2H}.grib2'
    if profile == 'rrfs':
        return 'rrfs.{init?fmt=%Y%m%d}/{init?fmt=%2H}/rrfs.t{init?fmt=%2H}z.2dfld.3km.f{lead?fmt=%3H}.conus.grib2'
    return ('rrfsens.{init?fmt=%Y%m%d}/{init?fmt=%2H}/m{member}/'
            'rrfs.t{init?fmt=%2H}z.m{member}.2dfld.3km.f'
            '{lead?fmt=%3H}.conus.grib2').replace('{member}', f'{member:03d}')


def sspf_relative(init, valid, fhr, profile, member):
    """Archived operational SSPF layout, independent of experimental MODEL label."""
    modsys = 'hrrr' if profile == 'hrrr' else 'rrfs'
    mod = {'hrrr': 'hrrr', 'rrfs': 'rrfs.m000ctl'}.get(profile)
    if profile == 'rrfsmem':
        mod = f'rrfsmem{member}.m000{member}'
    begin = valid - dt.timedelta(hours=24)
    return (f'atmos.{init:%Y%m%d}/{modsys}/{mod}.t{init:%H}z.'
            f'MXUPHL25_A24.SSPF.{begin:%Y%m%d%H}-{valid:%Y%m%d%H}.f{fhr:02d}.nc')


def build_severe_task(cfg, init_date, cycle, fhr, evs_root, products):
    if (tuple(products),) not in severe_request(cfg):
        raise ValueError('Unrequested severe products')
    experiment, model = cfg['experiment'], cfg['model']
    profile, model_id = model['verification_profile'], model['id']
    if profile not in MAX_LEAD or experiment['domain'] != 'conus':
        raise ValueError('Severe supports CONUS RRFS, HRRR and individual REFS members')
    member = validate_member(profile, model.get('member'))
    if not isinstance(model_id, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', model_id):
        raise ValueError('Invalid model.id')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', experiment['name']):
        raise ValueError('Invalid experiment.name')
    init = dt.datetime.strptime(f'{init_date}{int(cycle):02d}', '%Y%m%d%H')
    fhr = int(fhr)
    valid = init + dt.timedelta(hours=fhr)
    begin = valid - dt.timedelta(hours=24)
    if init.hour not in (0, 6, 12, 18) or valid.hour != 12 or not 24 <= fhr <= MAX_LEAD[profile]:
        raise ValueError('EVS severe requires a 00/06/12/18Z init, a 24h window ending at 12Z, and a supported forecast lead')
    inputs = cfg['input']
    root = expanded_path(inputs['root'])
    source_mode = inputs.get('severe_source', 'raw')
    if not products and source_mode != 'raw':
        raise ValueError('severe.prepare_only requires raw forecasts')
    if source_mode not in ('raw', 'prepared'):
        raise ValueError('input.severe_source must be raw or prepared')
    templates = inputs.get('templates', {})
    if not isinstance(templates, dict) or ('template' in inputs and 'templates' in inputs):
        raise ValueError('Use input.template or input.templates (a mapping), not both')
    product = 'pressure' if profile == 'hrrr' else 'surface'
    staging = get_staging_template(profile, 'raob', 0) if profile == 'hrrr' else get_staging_template(profile)
    forecasts = []
    if source_mode == 'raw':
        template = inputs.get('template', templates.get(product, staging))
        for lead in range(fhr - 23, fhr + 1):
            time = init + dt.timedelta(hours=lead)
            fields = dict(init_date=init.strftime('%Y%m%d'), cycle=init.strftime('%H'), fhr=lead,
                          member=member, valid_date=time.strftime('%Y%m%d'), valid_hour=time.strftime('%H'))
            forecasts.append(dict(lead=lead, source=str(root / template.format(**fields)), relative=staging.format(**fields)))
    else:
        if 'template' in inputs or 'templates' in inputs:
            raise ValueError('Prepared severe input uses the EVS SSPF archive layout; do not supply templates')
        relative = sspf_relative(init, valid, fhr, profile, member)
        forecasts.append(dict(lead=fhr, source=str(root / relative), relative=relative))
    obs = cfg.get('observations', {})
    if products and 'spc_root' not in obs:
        raise ValueError('Set observations.spc_root to the EVS-prepared SPC input root')
    obs_root = expanded_path(obs['spc_root']) if products else None
    observations = []
    for product in products:
        relative = f'atmos.{begin:%Y%m%d}/spc_lsr/spc.{product}.{begin:%Y%m%d%H}_{valid:%Y%m%d%H}.G211.nc'
        observations.append(dict(product=product, source=str(obs_root / relative), relative=relative))
    prep_config = f'{PREP_DIR}/GenEnsProd_fcst{"CAM" if profile == "hrrr" else "RRFS"}_MXUPHL_SurrogateSevere.conf'
    required = ['parm/metplus_config/machine.conf', MASK_HELPER,
                'scripts/stats/cam/exevs_stats_cam_severe.sh']
    if not products:
        required = required[:1]
    if source_mode == 'raw':
        upstream = f'scripts/prep/cam/exevs_prep_{profile}_severe.sh'
        required.extend([upstream, prep_config])
        if profile != 'hrrr':
            required.append('ush/cam/evs_rrfs_severe_prep.sh')
    required.extend(f'{STATS_DIR}/GridStat_fcstSSPF_obs{p.upper()}.conf' for p in products)
    case = f"{experiment['name']}_{init:%Y%m%d%H}_f{fhr:03d}_severe_spc_conus"
    if not products:
        case += '_prep'
    return dict(verification_case='severe', experiment=experiment['name'], model=profile,
                forecast_id=model_id, member=member, domain='conus',
                init_date=init.strftime('%Y%m%d'), cycle=init.strftime('%H'), fhr=fhr,
                vdate=valid.strftime('%Y%m%d'), vhour='12', accumulation=24,
                obs_type='spc', statistic='surrogate', variables=['MXUPHL25_A24'],
                severe_products=list(products), severe_source=source_mode,
                forecast_inputs=forecasts, spc_inputs=observations,
                accum_begin=begin.strftime('%Y%m%d%H'), accum_end=valid.strftime('%Y%m%d%H'),
                severe_met_template=severe_met_template(profile, member), severe_prep_config=prep_config,
                spcotlk_root=str(expanded_path(obs.get('spcotlk_root', obs_root))) if products else '',
                run_dir=str(expanded_path(cfg['output']['root']) / case),
                evs_root=str(expanded_path(evs_root)), required_evs_files=required)


def show_severe_plan(task):
    print(f"Case:    {task['experiment']}")
    print(f"Model:   {task['forecast_id']} (EVS profile: {task['model']})")
    if not task['severe_products']:
        print("Prepare forecast SSPF only (no verification)")
    else:
        print(f"Verify:  CONUS SSPF vs {', '.join(task['severe_products']).upper()} (G211)")
    print(f"Window:  {task['accum_begin']} to {task['accum_end']} UTC")
    print(f"Forecast source: {task['severe_source']}")
    problems = list(task.get("field_issues", [])) + environment_issues(task)
    seen = set()
    for label, items in [('Forecast', task['forecast_inputs']), ('Prepared SPC', task['spc_inputs'])]:
        for item in items:
            path = Path(item['source'])
            if path in seen:
                continue
            seen.add(path)
            source_label = 'Raw (prepare in job)' if item.get('prepare') else label
            print(f'  {source_label}: {path}')
            if not nonempty_file(path):
                problems.append(f'{source_label} missing/empty: {path}')
    show_outlooks(task)
    mask = Path(task.get('fix_root', '')) / 'masks/Bukovsky_G211_CONUS.nc'
    if task['severe_products'] and not nonempty_file(mask):
        problems.append(f'Missing EVS fixed mask: {mask}')
    for relative in missing_dependencies(task):
        problems.append(f"Missing EVS dependency: {Path(task['evs_root']) / relative}")
    print(f"Output:  {task['run_dir']}")
    print('Runtime: Not checked during planning')
    if problems:
        print('\nPreflight issues:')
        for problem in problems:
            print(f'  - {problem}')
    else:
        print('\nPreflight: Passed. No blocking input issues found.')
    return problems


stage_severe_task = stage_precip_task
