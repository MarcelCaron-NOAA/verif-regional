"""Shared request vocabulary, validation and time selection (Python 3.8+)."""
from copy import deepcopy
from datetime import datetime, timedelta
from difflib import get_close_matches
from pathlib import Path
import os
import re

import yaml


class RequestLoader(yaml.SafeLoader):
    """Reject duplicate settings instead of silently keeping the last value."""


def _mapping(loader, node):
    seen = set()
    # Explicit duplicate keys are errors; standard YAML merge keys still work.
    for key_node, _ in node.value:
        key = '<<' if key_node.tag == 'tag:yaml.org,2002:merge' else loader.construct_object(key_node)
        if not isinstance(key, (str, int, float, bool, type(None))):
            raise ValueError('YAML mapping keys must be scalars')
        if key in seen:
            raise ValueError(f'Duplicate YAML setting {key!r} at line {key_node.start_mark.line + 1}')
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader,node)


RequestLoader.add_constructor('tag:yaml.org,2002:map', _mapping)


def read_yaml(filename):
    path = Path(filename)
    try:
        obj = yaml.load(path.read_text(), Loader=RequestLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f'Invalid YAML in {path}: {exc}') from exc
    if not isinstance(obj, dict):
        raise ValueError(f'Expected a YAML mapping in {path}')
    return obj


def mapping(value, where):
    if not isinstance(value, dict):
        raise ValueError(f'{where} must be a mapping')
    return value


def keys(obj, allowed, where):
    mapping(obj, where)
    unknown = set(obj) - set(allowed)
    if unknown:
        details = []
        for key in sorted(unknown, key=str):
            near = get_close_matches(str(key), sorted(allowed), n=1, cutoff=.55)
            details.append(str(key) + (f' (did you mean {near[0]}?)' if near else ''))
        raise ValueError(f'{where}: unrecognized setting(s): {", ".join(details)}')


def rename(obj, old, new, where):
    if old in obj:
        if new in obj:
            raise ValueError(f'{where}: use {new} or its legacy alias {old}, not both')
        obj[new] = obj.pop(old)


def merge(base, override):
    """Merge mappings; replace lists/scalars and whole schedules/date selections."""
    out = deepcopy(base)
    for key, value in override.items():
        recursive = (isinstance(value, dict) and isinstance(out.get(key), dict)
                     and key not in ('forecast_hours', 'init_hours', 'valid_hours'))
        if recursive and key == 'dates':
            # Replacing a range with days (or vice versa) is unambiguous.
            if 'days' in value:
                out[key].pop('start', None)
                out[key].pop('end', None)
            elif 'start' in value or 'end' in value:
                out[key].pop('days', None)
        out[key] = merge(out[key], value) if recursive else deepcopy(value)
    return out


def path(value, parent):
    value = os.path.expandvars(os.path.expanduser(str(value)))
    if '$' in value:
        raise ValueError(f'Unresolved environment variable in path: {value}')
    return str((Path(parent) / value).resolve())


def choices(value):
    return [] if value is None else value if isinstance(value, list) else [value]


def integer(value):
    if isinstance(value, bool) or not re.fullmatch(r'-?\d+', str(value)):
        raise ValueError(f'Expected an integer, got {value!r}')
    return int(value)


def integer_choices(value):
    """An integer, list, inclusive range, or list containing ranges."""
    if value is None:
        return []
    values = []
    for item in choices(value):
        if isinstance(item, dict):
            keys(item, {'start', 'end', 'step'}, 'integer range')
            if not {'start', 'end'} <= set(item):
                raise ValueError('Range requires start and end')
            start, end, step = integer(item['start']), integer(item['end']), integer(item.get('step', 1))
            if step <= 0 or end < start or (end-start)//step > 100000:
                raise ValueError(f'Invalid range: {item}')
            values.extend(range(start, end+1, step))
        else:
            values.append(integer(item))
    if not values or len(set(values)) != len(values):
        raise ValueError(f'Expected a nonempty selection without duplicates: {value}')
    return values


def forecast_schedule(value):
    """Return (axis, hour->leads); a common list has axis None."""
    if value is None:
        return None, {}
    if isinstance(value, dict) and not {'start', 'end', 'step'} & set(value):
        by = value.get('by', 'init')
        if by not in ('init', 'valid'):
            raise ValueError('forecast_hours.by must be init or valid')
        result = {}
        for k, v in value.items():
            if k == 'by':
                continue
            h = integer(k)
            if h in result or not 0 <= h <= 23:
                raise ValueError(f'Invalid or repeated forecast_hours cycle: {k}')
            result[h] = integer_choices(v)
            if not result[h]:
                raise ValueError(f'forecast_hours.{k}: empty schedule')
        if not result:
            raise ValueError('forecast_hours schedule requires hour keys')
        return by, result
    return None, {None: integer_choices(value)}


def normalize_schedule(value):
    by, hours = forecast_schedule(value)
    # String keys make resolved requests and their fingerprints JSON-safe.
    return dict({'by':by}, **{str(k):v for k,v in hours.items()}) if by else value


def forecast_leads(value):
    return sorted({lead for group in forecast_schedule(value)[1].values() for lead in group})


def time_pairs(selection, maximum=None, allow_empty=False):
    """Permitted nominal (init hour, valid hour, lead) tuples; None = any lead."""
    inits = integer_choices(selection.get('init_hours')) or list(range(24))
    valids = set(integer_choices(selection.get('valid_hours')) or range(24))
    if any(not 0 <= h <= 23 for h in [*inits, *valids]):
        raise ValueError('init_hours and valid_hours must be 0–23')
    by, schedule = forecast_schedule(selection.get('forecast_hours'))
    leads = forecast_leads(selection.get('forecast_hours'))
    if any(h < 0 or (maximum is not None and h > maximum) for h in leads):
        raise ValueError(f'Forecast hours must be nonnegative' + (f' and <= {maximum}' if maximum is not None else ''))
    if not leads:
        return None
    pairs = [(i, (i+l)%24, l) for i in inits for l in leads
             if (i+l)%24 in valids and l in schedule.get(i if by=='init' else (i+l)%24 if by=='valid' else None, [])]
    if not pairs and not allow_empty:
        raise ValueError('Hour filters and forecast_hours select no forecast times')
    return sorted(pairs)


def date_value(value):
    try:
        return datetime.strptime(str(value).replace('-', ''), '%Y%m%d')
    except ValueError as exc:
        raise ValueError(f'Invalid date {value!r}; expected YYYYMMDD') from exc


def normalize_dates(value, default='valid', allow_days=False):
    dates = deepcopy(mapping(value, 'dates'))
    keys(dates, {'by', 'start', 'end', 'days'} if allow_days else {'by', 'start', 'end'}, 'dates')
    dates.setdefault('by', default)
    if dates['by'] not in ('init', 'valid'):
        raise ValueError('dates.by must be init or valid')
    if 'days' in dates:
        if {'start','end'} & set(dates) or not isinstance(dates['days'], list) or not dates['days']:
            raise ValueError('dates.days requires a nonempty list instead of start/end')
        days = []
        for value in dates['days']:
            if isinstance(value, dict):
                keys(value, {'start','end','step'}, 'dates.days range')
                start, end = date_value(value['start']), date_value(value['end'])
                step = integer(value.get('step',1))
                if step <= 0 or end < start:
                    raise ValueError('Invalid dates.days range')
                days.extend(start + timedelta(days=i) for i in range(0,(end-start).days+1,step))
            else:
                days.append(date_value(value))
        if len(days) != len(set(days)):
            raise ValueError('Duplicate dates.days selections')
        dates['days'] = [d.strftime('%Y%m%d') for d in sorted(days)]
    else:
        if not {'start', 'end'} <= set(dates):
            raise ValueError('dates requires start and end')
        start,end = date_value(dates['start']),date_value(dates['end'])
        if end < start:
            raise ValueError('dates.end precedes start')
        dates.update(start=start.strftime('%Y%m%d'),end=end.strftime('%Y%m%d'))
    return dates


def verification_cases(dates, selection):
    dates = normalize_dates(dates, default='init', allow_days=True)
    if 'days' in dates:
        days = [date_value(d) for d in dates['days']]
    else:
        start,end = date_value(dates['start']),date_value(dates['end'])
        days = [start+timedelta(days=i) for i in range((end-start).days+1)]
    pairs = time_pairs(selection, maximum=84)
    if pairs is None:
        raise ValueError('Verification requires selection.forecast_hours')
    by=forecast_schedule(selection['forecast_hours'])[0]
    if not (selection.get('init_hours') is not None or selection.get('valid_hours') is not None or by):
        raise ValueError('Verification requires init_hours, valid_hours or an hour-dependent forecast_hours schedule')
    cases = set()
    for d in days:
        for init,valid,lead in pairs:
            time = d+timedelta(hours=init) if dates['by']=='init' else d+timedelta(hours=valid-lead)
            cases.add((time.strftime('%Y%m%d'),time.hour,lead))
    return sorted(cases)


def check_kind(cfg, expected, command=None):
    plot = 'plotting' in cfg or 'plots' in cfg
    verify = 'verification' in cfg
    if plot and verify:
        raise ValueError('Use separate requests for verification and plotting; both task sections were supplied')
    if expected == 'plot' and not plot:
        raise ValueError('Expected a plotting request (plotting section). For verification use driver.py stats COMMAND REQUEST.yaml')
    if expected == 'stats' and plot:
        raise ValueError('This is a plotting request. Use driver.py plot COMMAND REQUEST.yaml')
    if expected == 'stats' and not verify:
        native = isinstance(cfg.get('input'), dict) and 'products' in cfg['input']
        if not native and isinstance(cfg.get('models'),dict) and cfg['models']:
            native = all(isinstance(m,dict) and isinstance(m.get('input'),dict)
                         and 'products' in m['input'] for m in cfg['models'].values())
        if not native:
            raise ValueError('Expected a verification section, or input.products for forecast-only fetch')
        if command != 'fetch':
            raise ValueError('Native forecast-only requests use fetch, not statistics commands')


def identity(value, where, pattern=r'[A-Za-z][A-Za-z0-9_]*'):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError(f'{where}: invalid name {value!r}')
    return value
