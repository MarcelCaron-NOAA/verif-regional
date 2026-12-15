"""Plan EVS CAM snowfall verification against matching NOHRSC products."""
import datetime as dt
import re
from pathlib import Path
import runpy

from ush.model_profiles import get_staging_template, validate_member
from ush.stats.precip_tasks import expanded_path, stage_precip_task, show_precip_plan


ACCUMULATIONS = (6, 24)
STATISTICS = ('categorical', 'neighborhood')
CATALOG = 'ush/cam/cam_stats_snowfall_var_defs.py'


def snowfall_request(cfg):
    verification = cfg.get('verification')
    if not isinstance(verification, dict) or set(verification) != {'snowfall'}:
        raise ValueError('Select only verification.snowfall')
    snowfall = verification['snowfall']
    if not isinstance(snowfall, dict) or set(snowfall) != {'nohrsc'}:
        raise ValueError('Expected verification.snowfall.nohrsc')
    options = snowfall['nohrsc']
    if not isinstance(options, dict) or set(options) != {'variables', 'accumulations', 'statistics'}:
        raise ValueError('snowfall.nohrsc requires variables, accumulations and statistics')
    for key, expected_type, supported in (
        ('variables', str, None), ('accumulations', int, ACCUMULATIONS),
        ('statistics', str, STATISTICS),
    ):
        values = options[key]
        if (not isinstance(values, list) or not values
                or any(type(v) is not expected_type for v in values)
                or len(set(values)) != len(values)
                or (supported is not None and any(v not in supported for v in values))):
            raise ValueError(f'Invalid snowfall.nohrsc.{key}: {values!r}')
    return [(acc, stat) for acc in options['accumulations'] for stat in options['statistics']]


def nohrsc_relative(valid, accumulation):
    return (f'{valid:%Y%m%d}/wgrbbul/nohrsc_snowfall/'
            f'sfav2_CONUS_{accumulation}h_{valid:%Y%m%d%H}_grid184.grb2')


def build_snowfall_task(cfg, init_date, cycle, fhr, evs_root, accumulation, statistic):
    experiment = cfg['experiment']
    model = cfg['model']
    profile, model_id = model['verification_profile'], model['id']
    if profile not in ('rrfs', 'hrrr', 'rrfsmem') or experiment['domain'] != 'conus':
        raise ValueError('Snowfall currently supports CONUS RRFS, HRRR and REFS members')
    if (accumulation, statistic) not in snowfall_request(cfg):
        raise ValueError('Unrequested snowfall accumulation/statistic')
    member = validate_member(profile, model.get('member'))
    if not isinstance(model_id, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', model_id):
        raise ValueError('Invalid model.id')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', experiment['name']):
        raise ValueError('Invalid experiment.name')
    evs_root = expanded_path(evs_root)
    catalog = runpy.run_path(str(evs_root / CATALOG))['generate_stats_jobs_dict']
    variables = cfg['verification']['snowfall']['nohrsc']['variables']
    for variable in variables:
        if profile not in catalog.get(variable, {}).get('nohrsc', {}):
            raise ValueError(f'Unsupported EVS snowfall variable: {variable}/{profile}')
    init = dt.datetime.strptime(f'{init_date}{int(cycle):02d}', '%Y%m%d%H')
    fhr = int(fhr)
    valid = init + dt.timedelta(hours=fhr)
    if fhr < accumulation:
        raise ValueError('Forecast lead is shorter than snowfall accumulation')
    if accumulation == 6 and valid.hour % 6:
        raise ValueError('6-hour NOHRSC verification requires a 6-hourly valid time')
    if accumulation == 24 and valid.hour != 12:
        raise ValueError('24-hour NOHRSC verification requires a 12Z valid time')
    inputs = cfg['input']
    root = expanded_path(inputs['root'])
    templates = inputs.get('templates', {})
    if not isinstance(templates, dict) or ('template' in inputs and 'templates' in inputs):
        raise ValueError('Use input.template or input.templates (a mapping), not both')
    staging = get_staging_template(profile)
    template = inputs.get('template', templates.get('surface', staging))
    forecasts = []
    # Both endpoints, including F000 when requested. EVS controls whether the
    # initial field is actually used for a given variable.
    for lead in (fhr - accumulation, fhr):
        end = init + dt.timedelta(hours=lead)
        fields = dict(init_date=init.strftime('%Y%m%d'), cycle=init.strftime('%H'),
                      fhr=lead, member=member, valid_date=end.strftime('%Y%m%d'),
                      valid_hour=end.strftime('%H'))
        forecasts.append({'lead': lead, 'source': str(root / template.format(**fields)),
                          'relative': staging.format(**fields)})
    obs = cfg.get('observations', {})
    if 'nohrsc_root' not in obs:
        raise ValueError('Set observations.nohrsc_root to the DCOM root')
    relative = nohrsc_relative(valid, accumulation)
    source = expanded_path(obs['nohrsc_root']) / relative
    case = (f"{experiment['name']}_{init:%Y%m%d%H}_f{fhr:03d}_snowfall_nohrsc_"
            f'{accumulation:02d}h_{statistic}')
    return dict(verification_case='snowfall', experiment=experiment['name'],
                model=profile, forecast_id=model_id, member=member, domain='conus',
                init_date=init.strftime('%Y%m%d'), cycle=init.strftime('%H'), fhr=fhr,
                vdate=valid.strftime('%Y%m%d'), vhour=valid.strftime('%H'),
                accumulation=accumulation, statistic=statistic, obs_type='nohrsc',
                obs_acc=accumulation, variables=list(variables), forecast_inputs=forecasts,
                nohrsc_inputs=[{'source': str(source), 'relative': relative}],
                run_dir=str(expanded_path(cfg['output']['root']) / case), evs_root=str(evs_root),
                required_evs_files=[CATALOG,
                    f'parm/evs_config/cam/config.evs.prod.stats.cam.atmos.snowfall.{profile}',
                    'parm/metplus_config/stats/cam/snowfall/PCPCombine_fcstCAM.conf',
                    'parm/metplus_config/stats/cam/snowfall/GridStat_fcstCAM_obsNOHRSC.conf',
                    'parm/metplus_config/machine.conf'])


# Same input/manifest staging contract as precipitation; no observation processing.
stage_snowfall_task = stage_precip_task
show_snowfall_plan = show_precip_plan
