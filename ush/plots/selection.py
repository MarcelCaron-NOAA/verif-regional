"""Small, composable selectors. Distinct physical/statistical definitions stay distinct."""
import re
from functools import lru_cache
import numpy as np
import pandas as pd
from .configuration import choices, integer_choices
from ush.configuration import time_pairs, forecast_schedule


def lead_hours(value):
    return _lead_hours(str(value))


@lru_cache(maxsize=4096)
def _lead_hours(value):
    value = value.zfill(6)
    if not value.isdigit():
        raise ValueError(f'Invalid MET forecast lead: {value}')
    return int(value[:-4]) + int(value[-4:-2])/60 + int(value[-2:])/3600


def prepare(data, copy=True):
    # The runner transfers ownership of its newly ingested frame. Other
    # callers keep the original nonmutating default.
    df = data.copy() if copy else data
    # A06 and A6 are the same duration, unlike different level types.
    for col in ('FCST_LEV','OBS_LEV'):
        df[col]=df[col].str.replace(r'^A0+(?=\d)', 'A',regex=True)
    df['VALID'] = pd.to_datetime(df['FCST_VALID_END'], format='%Y%m%d_%H%M%S')
    df['LEAD_HOURS'] = df['FCST_LEAD'].map(lead_hours)
    df['INIT'] = df['VALID'] - pd.to_timedelta(df['LEAD_HOURS'], unit='h')
    # The physical valid time is unchanged for time-lagged comparisons.
    if 'INIT_SHIFT_HOURS' in df:
        df['ACTUAL_INIT'] = df['INIT']
        df['ACTUAL_LEAD_HOURS'] = df['LEAD_HOURS']
        df['INIT'] -= pd.to_timedelta(df['INIT_SHIFT_HOURS'], unit='h')
        df['LEAD_HOURS'] += df['INIT_SHIFT_HOURS']
    df['INIT_HOUR'] = df['INIT'].dt.hour
    df['VALID_HOUR'] = df['VALID'].dt.hour
    df['INTERP_PNTS'] = pd.to_numeric(df['INTERP_PNTS'], errors='coerce')
    df['NBR_WIDTH'] = np.sqrt(df['INTERP_PNTS'])
    df.loc[~np.isclose(df['NBR_WIDTH'] % 1, 0), 'NBR_WIDTH'] = np.nan
    df['PRESSURE'] = pd.to_numeric(df['OBS_LEV'].str.extract(r'^P([0-9.]+)$')[0], errors='coerce')
    return df


def time_slots(dates, spec, available_hours):
    """Expected nominal time slots, respecting both hour filters and leads.

    If a primary-hour selection is absent, use hours observed in the selected
    records instead of assuming a model's nominal cadence. This is a coverage
    diagnostic/plot coordinate helper, never a source of verification cases.
    """
    by=dates['by']; other='valid' if by=='init' else 'init'
    hours=integer_choices(spec.get(by+'_hours')) or list(available_hours)
    other_hours=integer_choices(spec.get(other+'_hours'))
    pairs=time_pairs(spec, allow_empty=True)
    if pairs is not None:
        expected={pair[0 if by=='init' else 1] for pair in pairs}
        # Schedules explicitly specify the time slots even without hour filters.
        from ush.configuration import forecast_schedule
        if forecast_schedule(spec.get('forecast_hours'))[0]:
            hours=sorted(expected) if spec.get(by+'_hours') is None else [h for h in hours if h in expected]
        else:
            hours=[h for h in hours if h in expected]
    return [d+pd.Timedelta(hours=int(h)) for d in pd.date_range(dates['start'],dates['end'],freq='D') for h in hours]


def filter_dates(df, dates):
    col = dates['by'].upper()
    start = pd.Timestamp(dates['start'])
    end = pd.Timestamp(dates['end']) + pd.Timedelta(days=1)
    return df[df[col].ge(start) & df[col].lt(end)]


def value_mask(df, column, values, numeric=False):
    vals = integer_choices(values) if numeric else choices(values)
    if numeric:
        return df[column].isin(vals).to_numpy()
    if column in ('FCST_LEV','OBS_LEV'):
        vals=[re.sub(r'^A0+(?=\d)','A',str(v).upper()) for v in vals]
    return df[column].astype(str).str.upper().isin([str(v).upper() for v in vals]).to_numpy()


def filter_values(df, column, values, numeric=False):
    if values is None:
        return df
    return df.loc[value_mask(df,column,values,numeric)]


def parse_threshold(value):
    return _parse_threshold(str(value).strip())


@lru_cache(maxsize=8192)
def _parse_threshold(text):
    text = re.sub(r'^(ge|gt|le|lt|eq|ne)', lambda m: {'ge': '>=','gt': '>','le': '<=','lt': '<','eq': '==','ne': '!='}[m[0]], text, flags=re.I) if re.match(r'^(ge|gt|le|lt|eq|ne)', text) else text
    m = re.fullmatch(r'(>=|<=|==|!=|>|<|=)?\s*(-?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+)', text)
    return (m[1] or '', float(m[2])) if m else (None, np.nan)


def threshold_match(value, wanted):
    symbol, number = parse_threshold(value)
    for candidate in wanted:
        cs, cn = parse_threshold(candidate)
        if cs is not None and symbol is not None and (not cs or cs == symbol) and np.isclose(cn, number, rtol=1e-7, atol=1e-10):
            return True
        if str(value).upper() == str(candidate).upper():
            return True
    return False


def filter_thresholds(df, column, values):
    if values is None:
        return df
    wanted = choices(values)
    allowed = [v for v in df[column].unique() if threshold_match(v, wanted)]
    return df[df[column].isin(allowed)]


VARIABLE_COLUMNS = [('FCST_VAR','fcst_var_names'),('OBS_VAR','obs_var_names'),
                    ('FCST_LEV','fcst_var_levels'),('OBS_LEV','obs_var_levels')]
FIELD_FILTERS = {'regions':'VX_MASK','obs_types':'OBTYPE','levels':'FCST_LEV',
                 'obs_levels':'OBS_LEV','obs_variables':'OBS_VAR','interp_methods':'INTERP_MTHD',
                 'coverage_thresholds':'COV_THRESH'}
NUMERIC_FILTERS = {'init_hours':'INIT_HOUR','valid_hours':'VALID_HOUR','forecast_hours':'LEAD_HOURS',
                   'neighborhood_widths':'NBR_WIDTH','interp_points':'INTERP_PNTS'}


def variable_rules(cfg, spec, variable, kind):
    """Shared alternatives for header pruning and final dataframe selection."""
    defs = cfg.get('variable_definitions', {})
    family = spec['family']
    cases = [k for k in defs if k.startswith(family + '_')]
    if spec.get('observation'):
        observation = str(spec['observation']).lower()
        if family == 'severe' and observation == 'ppf': observation = 'lsr'
        case_name = 'ptype' if family == 'grid2obs' and variable.upper() == 'PTYPE' and observation == 'metar' else observation
        cases = [k for k in cases if k == family+'_'+case_name]
    rules = []
    for case in cases:
        ref = defs[case].get(kind, {}).get(variable)
        if not ref and kind=='PCT':
            ref = defs[case].get('PSTD', {}).get(variable)
        if ref:
            rules.append({col:ref[key] for col,key in VARIABLE_COLUMNS if ref.get(key)})
    return rules or [{'FCST_VAR':[variable]}]


def filter_variable(df, cfg, spec, variable, kind):
    matches = []
    for rule in variable_rules(cfg,spec,variable,kind):
        mask = np.ones(len(df), dtype=bool)
        for col,values in rule.items():
            mask &= value_mask(df,col,values)
        matches.append(df.loc[mask])
    if len(matches)==1 and matches[0].index.is_unique:
        return matches[0]
    return pd.concat(matches).loc[lambda x: ~x.index.duplicated()]


def observation_matches(value, observation, family, kind):
    """The severe LSR family includes PPF verification of surrogate probabilities."""
    obs = str(observation).upper()
    value = str(value).upper()
    if family == 'severe' and obs == 'LSR' and kind in ('NBRCTC','NBRCNT'):
        return value == 'PPF'
    return obs not in ('CCPA','MRMS','NOHRSC','LSR','PPF') or value.endswith(obs)


def select(df, cfg, spec, variable, kind):
    df = filter_dates(df, spec.get('dates', cfg['dates']))
    df = filter_values(df, 'LINE_TYPE', kind)
    df = filter_variable(df, cfg, spec, variable, kind)
    # Actual MET OBTYPE distinguishes these observation sources; point-stat
    # uses OBS for both METAR and RAOB, so their field/level definitions apply.
    observation = str(spec.get('observation','')).lower()
    if observation in ('ccpa','mrms','nohrsc','lsr','ppf'):
        df = df[df.OBTYPE.map(lambda v: observation_matches(v, observation, spec['family'], kind))]
    mask = np.ones(len(df), dtype=bool)
    for key, column in FIELD_FILTERS.items():
        if spec.get(key) is not None:
            mask &= value_mask(df,column,spec[key])
    scheduled=forecast_schedule(spec.get('forecast_hours'))[0] is not None
    for key, column in NUMERIC_FILTERS.items():
        if spec.get(key) is not None and not (scheduled and key=='forecast_hours'):
            mask &= value_mask(df,column,spec[key],numeric=True)
    pairs=time_pairs(spec) if scheduled else None
    if pairs:
        # Test whole hour/lead tuples, not independent unions of hours and leads.
        allowed=pd.MultiIndex.from_tuples(pairs)
        mask &= pd.MultiIndex.from_frame(df[['INIT_HOUR','VALID_HOUR','LEAD_HOURS']]).isin(allowed)
    if not mask.all():
        df = df.loc[mask]
    if kind=='MCTC':
        df=ptype_contingencies(df)
        spec=dict(spec)
        for key in ('thresholds','obs_thresholds'):
            if spec.get(key) is not None:
                vals=[]
                for v in choices(spec[key]):
                    category={'rain':1,'snow':2,'freezing rain':3,'ice pellets':4}.get(str(v).strip().lower())
                    op,num=parse_threshold(category if category is not None else v)
                    if op not in ('','==','>=','=') or num not in (1,2,3,4):
                        raise ValueError('PTYPE selection requires rain, snow, freezing rain, ice pellets, or category number 1–4')
                    vals.append(f'=={num:g}')
                spec[key]=vals
    df = filter_thresholds(df, 'FCST_THRESH', spec.get('thresholds'))
    df = filter_thresholds(df, 'OBS_THRESH', spec.get('obs_thresholds'))
    return df


def ptype_contingencies(df):
    """EVS's one-category-vs-rest PTYPE contingency decomposition.

    Only the established five-category PTYPE definition is supported, not an
    arbitrary interpretation of MCTC thresholds. Retain category identity.
    """
    if df.empty: return df
    if not df.FCST_VAR.str.upper().eq('PTYPE').all():
        raise ValueError('Only EVS PTYPE MCTC records are supported')
    for col in ('FCST_THRESH','OBS_THRESH'):
        if not all([parse_threshold(t) for t in v.split(',')]==[('>=',float(i)) for i in range(1,5)] for v in df[col].unique()):
            raise ValueError('PTYPE requires the EVS 1,2,3,4 category thresholds')
    if not df.N_CAT.eq(5).all(): raise ValueError('PTYPE requires five categories including no precipitation')
    parts=[]
    for i in range(1,5):
        part=df.copy()
        part['FY_OY']=part[f'F{i}_O{i}']
        part['FY_ON']=part[[f'F{i}_O{j}' for j in range(5) if j!=i]].sum(axis=1,min_count=4)
        part['FN_OY']=part[[f'F{j}_O{i}' for j in range(5) if j!=i]].sum(axis=1,min_count=4)
        part['FN_ON']=part.TOTAL-part.FY_OY-part.FY_ON-part.FN_OY
        part['FCST_THRESH']=part['OBS_THRESH']=f'=={i}'
        part['LINE_TYPE']='CTC'
        parts.append(part)
    return pd.concat(parts,ignore_index=True)
