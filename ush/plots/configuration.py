"""Resolve plotting requests without importing the scientific/graphics stack."""
from copy import deepcopy
from pathlib import Path
import os
import re
import yaml

ROOT = Path(__file__).resolve().parents[2]
DEFAULTS = ROOT / 'parm/plotting_defaults'
TYPES = ('fhrmean', 'vhrmean', 'timeseries', 'threshmean', 'vertprof', 'perfdiag', 'nbrscale', 'roc')
ALIASES = dict(lead_average='fhrmean', valid_hour_average='vhrmean', time_series='timeseries',
               threshold_average='threshmean', stat_by_level='vertprof', performance_diagram='perfdiag')
FAMILIES = ('grid2obs', 'precip', 'snowfall', 'radar', 'severe')


def merge(base, override):
    """Mappings merge recursively; lists/scalars replace rather than append."""
    out = deepcopy(base)
    for key, value in override.items():
        out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else deepcopy(value)
    return out


def path(value, parent):
    value = os.path.expanduser(os.path.expandvars(str(value)))
    if '$' in value:
        raise ValueError(f'Unresolved environment variable in path: {value}')
    return str((parent / value).resolve())


def read(pathname):
    p = Path(pathname).resolve()
    obj = yaml.safe_load(p.read_text())
    if not isinstance(obj, dict):
        raise ValueError(f'Expected a mapping in {p}')
    # User-facing alias; internally keep dataset identity distinct from MODEL.
    if 'models' in obj:
        if 'datasets' in obj:
            raise ValueError('Use either models or datasets, not both in the same YAML')
        obj['datasets'] = obj.pop('models')
    # Resolve paths at the layer in which they were declared.
    groups = [obj.get('dataset_defaults', {})]
    for section in ('datasets', 'dataset_definitions'):
        if isinstance(obj.get(section), dict):
            groups.extend(v for v in obj[section].values() if isinstance(v, dict))
    for group in groups:
        if group.get('root'):
            group['root'] = path(group['root'], p.parent)
        if group.get('files'):
            group['files'] = [path(x, p.parent) for x in group['files']]
    for group, keys in [('output', ['root']), ('runtime', ['schema_dir']), ('machine', ['profile'])]:
        for key in keys:
            if obj.get(group, {}).get(key):
                obj[group][key] = path(obj[group][key], p.parent)
    if 'presets' in obj:
        obj['presets'] = [path(x, p.parent) for x in obj['presets']]
    return obj


def choices(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def integer_choices(value):
    if isinstance(value, dict):
        start, end, step = (int(value[k]) for k in ('start', 'end', 'step'))
        if step <= 0 or end < start:
            raise ValueError(f'Invalid range: {value}')
        return list(range(start, end + 1, step))
    return [int(x) for x in choices(value)]


def resolve(filename):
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
    definitions = cfg.get('dataset_definitions', {})
    requested = request.get('datasets')
    cfg = merge(cfg, request)
    if isinstance(requested, list):
        requested = {x: {} for x in requested}
    if not isinstance(requested, dict) or not requested:
        raise ValueError('datasets must be a nonempty list or mapping')
    cfg['datasets'] = {}
    for ident, overrides in requested.items():
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', ident) or not isinstance(overrides or {}, dict):
            raise ValueError(f'Invalid dataset definition: {ident}')
        d = merge(cfg.get('dataset_defaults', {}), definitions.get(ident, {}))
        d = merge(d, overrides or {})
        if 'init_hour_shift' in d:
            raise ValueError(f'{ident}: unknown setting init_hour_shift; use init_shift_hours instead')
        shift=d.get('init_shift_hours',0)
        if isinstance(shift,bool) or not isinstance(shift,int):
            raise ValueError(f'{ident}: init_shift_hours must be a signed integer (e.g. -3 for a forecast initialized 3 hours earlier)')
        d['init_shift_hours']=shift
        d.setdefault('model', ident)
        d.setdefault('file_model', d['model'])
        d.setdefault('label', ident)
        d.setdefault('style', ident)
        d.setdefault('auto_shift_label', 'label' not in (overrides or {}))
        for col,aliases in d.get('record_aliases',{}).items():
            if col not in ('FCST_VAR','OBS_VAR','FCST_LEV','OBS_LEV','VX_MASK','OBTYPE') or not isinstance(aliases,dict):
                raise ValueError(f'{ident}: unsupported record_aliases field {col}')
        if d.get('source') not in ('evs', 'stat_files', 'verif_regional'):
            raise ValueError(f'{ident}: unknown dataset source')
        if not d.get('root') and not d.get('files'):
            raise ValueError(f'{ident}: specify root or files (or dataset_defaults.root)')
        if d['source'] == 'stat_files' and not (d.get('template') or d.get('files')):
            raise ValueError(f'{ident}: stat_files requires template or files')
        cfg['datasets'][ident] = d
    if not re.fullmatch(r'[A-Za-z0-9_-]+', str(cfg.get('name', ''))):
        raise ValueError('name must contain letters, digits, underscores or hyphens')
    dates = cfg.get('dates', {})
    from datetime import datetime
    for key in ('start', 'end'):
        dates[key] = datetime.strptime(str(dates[key]).replace('-', ''), '%Y%m%d').strftime('%Y%m%d')
    if dates['by'] not in ('valid', 'init') or dates['end'] < dates['start']:
        raise ValueError('Invalid dates: use by: valid or init, start <= end')
    cfg.setdefault('output', {}).setdefault('root', str(Path(filename).resolve().parent / 'plots'))
    if not cfg.get('plots'):
        raise ValueError('At least one plot request is required')
    for item in cfg['plots']:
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
