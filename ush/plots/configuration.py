"""Resolve plotting requests without importing the scientific/graphics stack."""
from copy import deepcopy
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
DEFAULTS = ROOT / 'parm/plotting_defaults'
TYPES = ('fhrmean', 'vhrmean', 'timeseries', 'threshmean', 'vertprof', 'perfdiag', 'nbrscale', 'roc')
ALIASES = dict(lead_average='fhrmean', valid_hour_average='vhrmean', time_series='timeseries',
               threshold_average='threshmean', stat_by_level='vertprof', performance_diagram='perfdiag')
FAMILIES = ('grid2obs', 'precip', 'snowfall', 'radar', 'severe')


from ush.configuration import (merge, path, read_yaml, choices, integer_choices,
                               keys, mapping, rename, normalize_dates, check_kind,
                               identity, time_pairs, normalize_schedule)

SELECTION = {'regions','init_hours','valid_hours','forecast_hours','levels','obs_levels',
             'obs_types','obs_variables','interp_methods','interp_points','neighborhood_widths',
             'thresholds','obs_thresholds','coverage_thresholds'}
PLOT_KEYS = {'type','family','variables','metrics','observation','line_type','hour_axis',
             'verification_grid','neighborhood_units','grid_spacing_km'}
DATASET_KEYS = {'source','root','files','template','model','file_model','label','style',
                'init_shift_hours','auto_shift_label','record_aliases','experiment',
                'desc','valid_search_days'}
LAYER_KEYS = {'name','datasets','dataset_defaults','dataset_definitions','dates','selection',
              'plots','output','machine','processing','appearance','runtime','presets',
              'styles','variable_names','variable_definitions','region_names','observation_names','resources','scratch'}
EVS_TEMPLATE = '{model}.{valid?fmt=%Y%m%d}/evs.stats.{model}.atmos.{family}.v{valid?fmt=%Y%m%d}.stat'


def processing_settings(value, where):
    keys(value, {'aggregation','metric_backend','equalization','confidence_intervals'}, where)
    if 'aggregation' in value and value['aggregation'] not in ('evs','pooled','case_mean'):
        raise ValueError(f'{where}.aggregation must be evs, pooled or case_mean')
    if 'metric_backend' in value and value['metric_backend'] not in ('native','metcalcpy'):
        raise ValueError(f'{where}.metric_backend must be native or metcalcpy')
    for group, allowed in [('equalization',{'enabled'}),
                           ('confidence_intervals',{'enabled','level','repetitions','min_samples','seed'})]:
        if group in value:
            keys(value[group], allowed, where+'.'+group)
            if 'enabled' in value[group] and type(value[group]['enabled']) is not bool:
                raise ValueError(f'{where}.{group}.enabled must be true or false')


def appearance_settings(value, where):
    keys(value, {'dpi','show_sample_sizes','missing_x','unit_conversion','grid','axis',
                 'show_logos','rc'}, where)
    if 'axis' in value:
        keys(value['axis'],set(),where+'.axis (axis overrides are not implemented; use rc)')
    if 'rc' in value:
        mapping(value['rc'], where+'.rc')


def dataset(value, parent, where):
    mapping(value, where)
    for old,new in [('use_name','model'),('verification_request','experiment')]:
        rename(value,old,new,where)
    if 'init_hour_shift' in value:
        raise ValueError(f'{where}: unknown setting init_hour_shift; use init_shift_hours instead')
    keys(value, DATASET_KEYS, where)
    if value.get('source')=='stat_files':
        value['source']='custom'
    if value.get('files') and 'source' not in value:
        value['source']='custom'
    if value.get('root'):
        value['root']=path(value['root'],parent)
    if 'files' in value:
        if not isinstance(value['files'],list) or not value['files'] or not all(isinstance(x,str) and x for x in value['files']):
            raise ValueError(f'{where}.files must be a nonempty list of paths or wildcard patterns')
        value['files']=[path(x,parent) for x in value['files']]
    if isinstance(value.get('style'),dict):
        rename(value['style'],'extends','base',where+'.style')
        keys(value['style'],{'base','color','marker','markersize','linestyle','linewidth'},where+'.style')
    if value.get('files') and value.get('template'):
        raise ValueError(f'{where}: select files or template, not both')
    return value


def merge_dataset(base, override):
    base=deepcopy(base)
    if 'source' in override and override['source']!=base.get('source'):
        for key in ('files','template','experiment','valid_search_days'):
            base.pop(key,None)
    if override.get('files'):
        base.pop('template',None)
    elif override.get('template'):
        base.pop('files',None)
    elif 'root' in override and base.get('files'):
        raise ValueError('Model root cannot override inherited explicit files; specify files or a source/template')
    return merge(base,override)


def read(pathname):
    p=Path(pathname).resolve()
    obj=read_yaml(p)
    if 'models' in obj and 'datasets' in obj:
        raise ValueError('Use either models or datasets, not both in the same YAML')
    rename(obj,'models','datasets',str(p))
    rename(obj,'plotting','plots',str(p))
    keys(obj,LAYER_KEYS,str(p))
    from ush.job_config import normalize_request
    normalize_request(obj,p.parent)
    if 'dataset_defaults' in obj:
        dataset(obj['dataset_defaults'],p.parent,'dataset_defaults')
    for section in ('datasets','dataset_definitions'):
        if isinstance(obj.get(section),dict):
            for ident,value in obj[section].items():
                obj[section][ident]=dataset({} if value is None else value,p.parent,f'{section}.{ident}')
    for group, allowed in [('output',{'root'}),('runtime',{'schema_dir'}),('machine',{'profile'})]:
        if group in obj:
            keys(obj[group],allowed,group)
            for key in allowed:
                if obj[group].get(key): obj[group][key]=path(obj[group][key],p.parent)
    if 'selection' in obj:
        keys(obj['selection'],SELECTION,'selection')
        if 'forecast_hours' in obj['selection']:
            obj['selection']['forecast_hours']=normalize_schedule(obj['selection']['forecast_hours'])
    if 'processing' in obj: processing_settings(obj['processing'],'processing')
    if 'appearance' in obj: appearance_settings(obj['appearance'],'appearance')
    if 'presets' in obj:
        if not isinstance(obj['presets'],list): raise ValueError('presets must be a list of YAML paths')
        obj['presets']=[path(x,p.parent) for x in obj['presets']]
    if 'styles' in obj:
        for name,style in mapping(obj['styles'],'styles').items():
            rename(mapping(style,f'styles.{name}'),'extends','base',f'styles.{name}')
            keys(style,{'base','color','marker','markersize','linestyle','linewidth'},f'styles.{name}')
    return obj


def normalize_plot(item, cfg, number):
    where=f'plotting[{number}]'
    keys(item,PLOT_KEYS|SELECTION|{'dates','processing','appearance','overrides'},where)
    override=item.pop('overrides',{})
    keys(override,{'models','selection','dates','processing','appearance'},where+'.overrides')
    if 'models' in override:
        names=override['models']
        if not isinstance(names,list) or not names or any(not isinstance(n,str) or n not in cfg['datasets'] for n in names) or len(set(names))!=len(names):
            raise ValueError(f'{where}.overrides.models must be a nonempty list of distinct requested models')
        item['models']=names
    selection=override.get('selection',{})
    keys(selection,SELECTION,where+'.overrides.selection')
    if set(selection)&set(item):
        raise ValueError(f'{where}: do not specify the same selection both directly and in overrides.selection')
    item.update(selection)
    for group, validator in [('processing',processing_settings),('appearance',appearance_settings)]:
        if group in override:
            if group in item: raise ValueError(f'{where}: use {group} or overrides.{group}, not both')
            item[group]=override[group]
        if group in item: validator(item[group],where+'.'+group)
    if 'dates' in override:
        if 'dates' in item: raise ValueError(f'{where}: use dates or overrides.dates, not both')
        item['dates']=override['dates']
    if 'dates' in item: item['dates']=normalize_dates(merge(cfg['dates'],mapping(item['dates'],where+'.dates')))
    if 'forecast_hours' in item: item['forecast_hours']=normalize_schedule(item['forecast_hours'])
    time_pairs(merge(cfg.get('selection',{}), {k:v for k,v in item.items() if k in SELECTION}))
    return item


def plot_models(cfg,spec):
    return spec.get('models',list(cfg['datasets']))


def family_models(cfg,family):
    return [ident for ident in cfg['datasets']
            if any(p['family']==family and ident in plot_models(cfg,p) for p in cfg['plots'])]


def resolve(filename):
    check_kind(read_yaml(filename),'plot')
    request = read(filename)
    cfg = {}
    for file in sorted(DEFAULTS.glob('*.yaml')):
        cfg = merge(cfg, read(file))
    for preset in request.get('presets', []):
        layer = read(preset)
        if layer.get('presets'):
            raise ValueError('Nested presets are not supported; list them in the request')
        cfg = merge(cfg, layer)
    # Dataset selection is not a recursive union with reusable definitions.
    requested = request.get('datasets')
    cfg = merge(cfg, request)
    definitions = cfg.get('dataset_definitions', {})
    if isinstance(requested, list):
        requested = {x: {} for x in requested}
    if not isinstance(requested, dict) or not requested:
        raise ValueError('datasets must be a nonempty list or mapping')
    cfg['datasets'] = {}
    for ident, overrides in requested.items():
        if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', ident) or not isinstance(overrides or {}, dict):
            raise ValueError(f'Invalid dataset definition: {ident}')
        d = merge_dataset(cfg.get('dataset_defaults', {}), definitions.get(ident, {}))
        d = merge_dataset(d, overrides or {})
        if 'init_hour_shift' in d:
            raise ValueError(f'{ident}: unknown setting init_hour_shift; use init_shift_hours instead')
        shift=d.get('init_shift_hours',0)
        if isinstance(shift,bool) or not isinstance(shift,int):
            raise ValueError(f'{ident}: init_shift_hours must be a signed integer (e.g. -3 for a forecast initialized 3 hours earlier)')
        d['init_shift_hours']=shift
        d.setdefault('model', ident)
        d.setdefault('file_model', d['model'])
        d.setdefault('label', ident)
        if 'style' in d and isinstance(d['style'],str) and d['style'] not in cfg['styles']:
            raise ValueError(f'{ident}: unknown style {d["style"]!r}')
        d.setdefault('style', ident)
        d.setdefault('auto_shift_label', 'label' not in (overrides or {}))
        if isinstance(d['style'],dict) and 'base' in d['style'] and d['style']['base'] not in cfg['styles']:
            raise ValueError(f'{ident}: unknown style.base {d["style"]["base"]}')
        for col,aliases in d.get('record_aliases',{}).items():
            if col not in ('FCST_VAR','OBS_VAR','FCST_LEV','OBS_LEV','VX_MASK','OBTYPE') or not isinstance(aliases,dict):
                raise ValueError(f'{ident}: unsupported record_aliases field {col}')
        if d.get('source') not in ('evs', 'custom', 'verif_regional'):
            raise ValueError(f'{ident}: unknown dataset source')
        if not d.get('root') and not d.get('files'):
            raise ValueError(f'{ident}: specify root or files (or dataset_defaults.root)')
        if d['source']=='evs': d.setdefault('template',EVS_TEMPLATE)
        if d['source']=='custom' and not (d.get('template') or d.get('files')):
            raise ValueError(f'{ident}: custom requires template or files')
        if d.get('experiment') and d['source']!='verif_regional':
            raise ValueError(f'{ident}: verification_request only applies to verif_regional')
        if not isinstance(d['model'],str) or not d['model'].strip() or any(c.isspace() for c in d['model']):
            raise ValueError(f'{ident}: use_name must be a nonempty model name without whitespace')
        cfg['datasets'][ident] = d
    if not re.fullmatch(r'[A-Za-z0-9_-]+', str(cfg.get('name', ''))):
        raise ValueError('name must contain letters, digits, underscores or hyphens')
    cfg['dates'] = normalize_dates(cfg.get('dates', {}))
    cfg.setdefault('output', {}).setdefault('root', str(Path(filename).resolve().parent / 'plots'))
    if not cfg.get('plots'):
        raise ValueError('At least one plot request is required')
    if not isinstance(cfg['plots'],list): raise ValueError('plotting must be a list')
    for number,item in enumerate(cfg['plots'],1):
        normalize_plot(item,cfg,number)
        item['type'] = ALIASES.get(item['type'], item['type'])
        if item['type'] not in TYPES:
            raise ValueError(f'Unsupported plot type: {item["type"]}')
        if item.get('family') not in FAMILIES:
            raise ValueError(f'Unknown verification family: {item.get("family")}')
        if not choices(item.get('variables')):
            raise ValueError('Each plot requires variables')
        if item['type'] not in ('perfdiag', 'roc') and not choices(item.get('metrics')):
            raise ValueError('Each line plot requires metrics')
    return cfg
