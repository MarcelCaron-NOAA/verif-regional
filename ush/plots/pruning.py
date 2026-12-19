"""Reject unrequested STAT headers before allocating statistical row objects.

The dataframe selection remains authoritative. These conservative predicates
share its variable definitions and normalization; no scientific calculations
or transformations of the underlying STAT records happen during pruning.
"""
from datetime import datetime, timedelta
from functools import lru_cache
import math
import re
from .configuration import choices, integer_choices
from ush.configuration import time_pairs, forecast_schedule
from .selection import variable_rules, FIELD_FILTERS, NUMERIC_FILTERS, lead_hours, threshold_match, observation_matches


def normalized(col, value):
    text = str(value).upper()
    return re.sub(r'^A0+(?=\d)', 'A', text) if col in ('FCST_LEV','OBS_LEV') else text


def values_for(col, values):
    return frozenset(normalized(col,v) for v in choices(values))


class HeaderFilter:
    def __init__(self, cfg, specs, dataset, inspect=False):
        from .plot_specs import candidate_types
        self.shift = dataset.get('init_shift_hours',0)
        self.aliases = dataset.get('record_aliases',{})
        self.rules = {}
        for spec in specs:
            dates = spec.get('dates',cfg['dates'])
            start = datetime.strptime(str(dates['start']).replace('-',''),'%Y%m%d')
            end = datetime.strptime(str(dates['end']).replace('-',''),'%Y%m%d')+timedelta(days=1)
            scheduled=forecast_schedule(spec.get('forecast_hours'))[0] is not None
            numeric = {col:frozenset(integer_choices(spec[key])) for key,col in NUMERIC_FILTERS.items() if spec.get(key) is not None and not (scheduled and key=='forecast_hours')}
            fields = {col:values_for(col,spec[key]) for key,col in FIELD_FILTERS.items() if spec.get(key) is not None}
            obs = str(spec.get('observation','')).upper()
            for kind in candidate_types(spec):
                variables = [{col:values_for(col,v) for col,v in rule.items()}
                             for rule in variable_rules(cfg,spec,spec['variable'],kind)]
                thresholds = {} if inspect or kind=='MCTC' else {col:choices(spec[key]) for key,col in [('thresholds','FCST_THRESH'),('obs_thresholds','OBS_THRESH')] if spec.get(key) is not None}
                self.rules.setdefault(kind,[]).append((dates['by'],start,end,numeric,fields,obs,variables,thresholds,spec['family'],frozenset(time_pairs(spec) or []) if scheduled else frozenset()))
        # A union of all allowed raw forecast-variable names is a safe,
        # inexpensive first rejection. A rule without FCST_VAR disables it.
        # Include alias source spellings, not only their canonical targets.
        self.forecast_vars = set()
        for rules in self.rules.values():
            for rule in rules:
                for variable in rule[6]:
                    if 'FCST_VAR' not in variable:
                        self.forecast_vars = None
                        break
                    self.forecast_vars.update(variable['FCST_VAR'])
                if self.forecast_vars is None:
                    break
            if self.forecast_vars is None:
                break
        if self.forecast_vars is not None:
            self.forecast_vars.update(str(raw).upper()
                                      for raw, canonical in self.aliases.get('FCST_VAR', {}).items()
                                      if normalized('FCST_VAR', canonical) in self.forecast_vars)
            self.forecast_vars = frozenset(self.forecast_vars)
        self._time = lru_cache(maxsize=32768)(self._time)
        self._static = lru_cache(maxsize=8192)(self._static)
        self._positions = {}

    def _time(self, valid, lead):
        valid = datetime.strptime(valid,'%Y%m%d_%H%M%S')
        lead = lead_hours(lead)+self.shift
        init = valid-timedelta(hours=lead)
        return init,valid,lead

    def _static(self, kind, header):
        # Cache repeated field/region/threshold combinations across dates/leads.
        cols = ('FCST_VAR','OBS_VAR','FCST_LEV','OBS_LEV','VX_MASK','OBTYPE',
                'INTERP_MTHD','INTERP_PNTS','COV_THRESH','FCST_THRESH','OBS_THRESH')
        raw = dict(zip(cols,header))
        vals = {col:normalized(col,self.aliases.get(col,{}).get(v,v)) for col,v in raw.items()}
        found=[]
        for i,(_,_,_,num,fields,obs,variables,thresholds,family,pairs) in enumerate(self.rules[kind]):
            if any(vals[c] not in allowed for c,allowed in fields.items()): continue
            if not observation_matches(vals['OBTYPE'], obs, family, kind): continue
            if not any(all(vals[c] in allowed for c,allowed in rule.items()) for rule in variables): continue
            if any(not threshold_match(raw[c],wanted) for c,wanted in thresholds.items()): continue
            if 'INTERP_PNTS' in num or 'NBR_WIDTH' in num:
                try: points=float(raw['INTERP_PNTS']); width=math.sqrt(points)
                except ValueError: continue
                if 'INTERP_PNTS' in num and points not in num['INTERP_PNTS']: continue
                if 'NBR_WIDTH' in num and width not in num['NBR_WIDTH']: continue
            found.append(i)
        return tuple(found)

    def __call__(self, prefix, tokens, kind):
        if kind not in self.rules: return False
        if prefix not in self._positions:
            cols=('FCST_VAR','OBS_VAR','FCST_LEV','OBS_LEV','VX_MASK','OBTYPE','INTERP_MTHD',
                  'INTERP_PNTS','COV_THRESH','FCST_THRESH','OBS_THRESH','FCST_VALID_END','FCST_LEAD')
            self._positions[prefix]=tuple(prefix.index(c) for c in cols)
        positions=self._positions[prefix]
        possible=self._static(kind,tuple(tokens[i] for i in positions[:-2]))
        if not possible: return False
        init,valid,lead=self._time(tokens[positions[-2]],tokens[positions[-1]])
        if lead < 0: return False
        for i in possible:
            by,start,end,num,*_,pairs=self.rules[kind][i]
            if not start <= (init if by=='init' else valid) < end: continue
            if any(key in num and v not in num[key] for key,v in [('INIT_HOUR',init.hour),('VALID_HOUR',valid.hour),('LEAD_HOURS',lead)]): continue
            if pairs and (init.hour,valid.hour,lead) not in pairs: continue
            return True
        return False
