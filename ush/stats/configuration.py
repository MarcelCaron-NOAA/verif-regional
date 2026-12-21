"""Translate human-facing verification requests to existing EVS task builders.

Canonical requests keep one model identity, one common time vocabulary, and
optional model-specific overrides. Legacy requests retain their output layout.
"""
from copy import deepcopy
from pathlib import Path
import re

from ush.configuration import (keys, mapping, merge, rename, identity, path,
                               normalize_dates, verification_cases, check_kind, normalize_schedule)

FAMILIES = {'grid2obs','precip','radar','snowfall','severe'}
TIME_KEYS = {'init_hours','valid_hours','forecast_hours'}
INPUT_KEYS = {'root','template','templates','products','severe_source'}
OBS_KEYS = {'root','metar_source','ccpa_root','ccpa_source','mrms_root','mrms_source',
            'mrms_layout','nohrsc_root','spc_root','spcotlk_root','raw_mrms_root',
            'raw_spc_root','evs_prep_root','use_evs_prep','prepared_cache'}
OBS_GROUPS = {'prepbufr':{'root','metar_source'},
              'ccpa':{'root','input_accumulation_hours'},
              'nohrsc':{'root'},
              'mrms':{'raw_root','prepared_root','use_prepared','input_accumulation_hours'},
              'spc':{'raw_root','prepared_root','use_prepared','outlook_root'}}
TOP = {'name','models','dates','selection','verification','input','observations',
       'output','machine','environment','archive','experiment','model','forecast','resources','scratch'}


def input_settings(value, where):
    keys(value, INPUT_KEYS, where)
    if 'template' in value and 'templates' in value:
        raise ValueError(f'{where}: choose template or templates, not both')
    if 'templates' in value:
        keys(value['templates'],{'surface','pressure'},where+'.templates')
    for k in ('root','template'):
        if k in value and (not isinstance(value[k],str) or not value[k]):
            raise ValueError(f'{where}.{k} must be a nonempty string')


def observations(value, parent):
    """Normalize by observation source. Keep legacy options as aliases."""
    obs = deepcopy(mapping(value, 'observations'))
    keys(obs, OBS_KEYS|set(OBS_GROUPS), 'observations')
    # Mode flags remain source-specific until a task family is chosen.
    prepared = {}
    def add(key,val,where):
        if key in obs:
            raise ValueError(f'{where} conflicts with observations.{key}')
        obs[key]=val
    for group,allowed in OBS_GROUPS.items():
        if group not in obs:
            continue
        obj=obs.pop(group)
        keys(obj,allowed,'observations.'+group)
        for k,v in obj.items():
            where=f'observations.{group}.{k}'
            if k=='use_prepared':
                if type(v) is not bool: raise ValueError(f'{where} must be true or false; omit for automatic')
                if 'use_evs_prep' in obs or group=='mrms' and 'mrms_layout' in obs:
                    raise ValueError(f'{where}: conflicts with legacy preparation options')
                prepared[group]=v
            elif k=='input_accumulation_hours':
                if type(v) is not int or v not in (1,3,24):
                    raise ValueError(f'{where} must be 1, 3 or 24; omit for automatic')
                add(group+'_source',{1:'hourly',3:'3hourly',24:24}[v],where)
            elif k=='metar_source': add(k,v,where)
            elif k=='root': add('root' if group=='prepbufr' else group+'_root',v,where)
            elif k=='raw_root': add('raw_'+group+'_root',v,where)
            elif k=='prepared_root': add(group+'_root',v,where)
            elif k=='outlook_root': add('spcotlk_root',v,where)
    for k,v in list(obs.items()):
        if k.endswith('_root') or k=='root' or k=='prepared_cache' and isinstance(v,str):
            if v=='auto':
                if k!='root': obs.pop(k)
            else:
                if not isinstance(v,str) or not v: raise ValueError(f'observations.{k} must be a path')
                obs[k]=path(v,parent)
    if 'use_evs_prep' in obs and type(obs['use_evs_prep']) is not bool:
        raise ValueError('observations.use_evs_prep must be true or false')
    if obs.get('metar_source','auto') not in ('auto','nam','rrfs'):
        raise ValueError('observations.prepbufr.metar_source must be auto, nam or rrfs')
    if 'prepared_cache' in obs and not isinstance(obs['prepared_cache'],(bool,str)):
        raise ValueError('observations.prepared_cache must be true, false or a private directory')
    return obs,prepared


def family_observations(cfg, prepared):
    """Use only the relevant preparation mode; optional SPC outlooks share SPC mode."""
    obs=cfg.get('observations',{})
    verify=cfg.get('verification',{})
    if 'mrms' in (verify.get('precip') or {}) or 'radar' in verify:
        if 'mrms' in prepared:
            obs['use_evs_prep']=prepared['mrms']
            obs['mrms_layout']='evs' if prepared['mrms'] else 'raw'
            obs['require_prepared']=prepared['mrms']
            if not prepared['mrms']: obs.pop('mrms_root',None)
    if 'severe' in verify and 'spc' in prepared:
        obs['use_evs_prep']=prepared['spc']
        obs['require_prepared']=prepared['spc']
        if not prepared['spc']: obs.pop('spc_root',None)
    if 'radar' in verify and ('spc' in prepared or 'mrms' in prepared):
        obs['outlook_use_prepared']=prepared.get('spc','auto')
    cfg['observations']=obs


def resolve(filename, raw, command):
    """Return [(single-model request, canonical-layout flag), ...]."""
    check_kind(raw,'stats',command)
    cfg=deepcopy(raw)
    keys(cfg,TOP,'verification request')
    parent=Path(filename).resolve().parent
    from ush.job_config import normalize_request
    normalize_request(cfg,parent)
    for group,allowed in [('output',{'root','severe_source'}),('machine',{'profile'}),
                          ('environment',{'setup_script','fix_root'}),('archive',{'root','cache','forecasts'})]:
        if group in cfg: keys(cfg[group],allowed,group)
    if 'output' not in cfg and 'verification' in cfg:
        raise ValueError('Set output.root for verification')
    if 'output' in cfg:
        out=cfg['output']
        # An old example repeated severe_source in the output section.
        if 'severe_source' in out:
            if out['severe_source'] != cfg.get('input',{}).get('severe_source'):
                raise ValueError('output.severe_source is unused; set input.severe_source instead')
            out.pop('severe_source')
        out['root']=path(out['root'],parent)
    if 'machine' not in cfg or not cfg['machine'].get('profile'):
        raise ValueError('Set machine.profile for verification or archive retrieval')
    cfg['machine']['profile']=path(cfg['machine']['profile'],parent)
    if 'environment' in cfg:
        for k,v in cfg['environment'].items():
            if v: cfg['environment'][k]=path(v,parent)
    if 'input' in cfg: input_settings(cfg['input'],'input')
    if 'verification' in cfg:
        if 'products' in cfg.get('input',{}):
            raise ValueError('input.products is only for forecast-only fetch; verification selects its required products')
        keys(cfg['verification'], FAMILIES,'verification')
        if len(cfg['verification'])!=1:
            raise ValueError('Select exactly one verification family in a request (grid2obs may include METAR and RAOB)')
    canonical = any(k in cfg for k in ('name','models','dates','selection'))
    if not canonical:
        keys(cfg['experiment'],{'name','domain','init_date','init_dates','cycle','cycles','forecast_hour',
              'forecast_hours','forecast_hours_by_cycle','model','verification'},'experiment')
        if 'model' in cfg and 'forecast' in cfg: raise ValueError('Use model or forecast, not both')
        if 'model' in cfg or 'forecast' in cfg:
            keys(cfg.get('model',cfg.get('forecast')),{'id','verification_profile','member'},'model')
        cfg['observations'],prepared=observations(cfg.get('observations',{}),parent)
        family_observations(cfg,prepared)
        cfg.setdefault('input',{})
        if cfg['input'].get('root') not in (None,'auto','archive'):
            cfg['input']['root']=path(cfg['input']['root'],parent)
        return [(cfg,False)]

    if any(k in cfg for k in ('experiment','model','forecast')):
        raise ValueError('Use name, models, dates and selection instead of legacy experiment/model/forecast, not both')
    name=identity(cfg.get('name'),'name',r'[A-Za-z0-9_-]+')
    models=cfg.pop('models',None)
    if isinstance(models,list):
        if not all(isinstance(k,str) for k in models) or len(set(models))!=len(models):
            raise ValueError('models must contain distinct names')
        models={m:{} for m in models}
    if not isinstance(models,dict) or not models: raise ValueError('models must be a nonempty list or mapping')
    cfg.pop('name')
    cfg['dates']=normalize_dates(cfg.get('dates',{}),default='init',allow_days=True)
    cfg.setdefault('selection',{})
    keys(cfg['selection'],TIME_KEYS|{'domain'},'selection')
    result=[]
    if len({str(k).lower() for k in models})!=len(models):
        raise ValueError('Model names must also be distinct ignoring capitalization')
    for ident, opt in models.items():
        identity(ident,'models key')
        opt={} if opt is None else deepcopy(opt)
        keys(opt,{'verification_profile','member','input','overrides'},f'models.{ident}')
        profile=opt.get('verification_profile', ident if ident in ('rrfs','hrrr','rap') else None)
        match=re.fullmatch(r'rrfsmem([1-9])',ident)
        if profile is None and match: profile='rrfsmem'
        if profile is None:
            raise ValueError(f'models.{ident}: set verification_profile (e.g. rrfs)')
        member=opt.get('member',int(match[1]) if match and profile=='rrfsmem' else None)
        child=deepcopy(cfg)
        child['model']={'id':ident,'verification_profile':profile}
        if member is not None: child['model']['member']=member
        if 'input' in opt:
            input_settings(opt['input'],f'models.{ident}.input')
            child['input']=merge(child.get('input',{}),opt['input'])
        over=opt.get('overrides',{})
        keys(over,{'selection','dates'},f'models.{ident}.overrides')
        if 'selection' in over: keys(over['selection'],TIME_KEYS|{'domain'},f'models.{ident}.overrides.selection')
        child=merge(child,over)
        child['dates']=normalize_dates(child['dates'],default='init',allow_days=True)
        selection=child['selection']
        if 'forecast_hours' in selection: selection['forecast_hours']=normalize_schedule(selection['forecast_hours'])
        child['experiment']={'name':name,'domain':selection.get('domain','conus')}
        # Fail before forming any tasks, not midway through submission.
        verification_cases(child['dates'],selection)
        child['observations'],prepared=observations(child.get('observations',{}),parent)
        family_observations(child,prepared)
        inp=child.setdefault('input',{})
        input_settings(inp,f'models.{ident}.input')
        if 'products' in inp and 'verification' in child:
            raise ValueError(f'models.{ident}.input.products is only for forecast-only fetch')
        if inp.get('root') not in (None,'auto','archive'):
            inp['root']=path(inp['root'],parent)
        if inp.get('root') in (None,'auto') and ident not in ({profile} | ({f'rrfsmem{member}'} if profile=='rrfsmem' else set())):
            raise ValueError(f'models.{ident}: custom model requires input.root; refusing to assume operational forecasts')
        result.append((child,True))
    return result


def apply_machine(cfg, machine):
    """Resolve omitted roots from machine settings, never guessing experimental data."""
    paths=machine.get('paths',{})
    model=cfg.get('model',cfg.get('forecast',{}))
    profile=model.get('verification_profile',cfg['experiment'].get('model'))
    ident=model.get('id',profile)
    inp=cfg.setdefault('input',{})
    if inp.get('root','auto')=='auto' and not cfg.get('archive',{}).get('forecasts',False):
        if ident not in ({profile}|({f"rrfsmem{model.get('member')}"} if profile=='rrfsmem' else set())):
            raise ValueError(f'{ident}: custom model requires input.root')
        root=paths.get('forecast_roots',{}).get(profile)
        if not root: raise ValueError(f'{ident}: set input.root or machine paths.forecast_roots.{profile}')
        inp['root']=root
    if inp.get('root')=='archive' and not cfg.get('archive',{}).get('forecasts',False):
        raise ValueError('input.root: archive requires archive.forecasts: true')
    obs=cfg.setdefault('observations',{})
    for k in ('ccpa_root','nohrsc_root'):
        if paths.get(k): obs.setdefault(k,paths[k])


def set_run_layout(task,cfg):
    """New requests are grouped by request name and model without collisions."""
    name=cfg['experiment']['name']
    original=Path(task['run_dir'])
    stem=original.name
    prefix=name+'_'
    if stem.startswith(prefix): stem=stem[len(prefix):]
    task['run_dir']=str(original.parent/name/task['forecast_id']/stem)
