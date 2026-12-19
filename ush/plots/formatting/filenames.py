"""Human-readable EVS-inspired filenames; full identity stays in manifests."""
import hashlib
import json
import re
from .labels import neighborhood_width, date_hours, conversion, distinct_observation_threshold
from ..selection import parse_threshold


def token(value):
    return re.sub(r'[^A-Za-z0-9_-]+','_',str(value)).strip('_')


def numbers(values, pad=2):
    """Represent regular selections compactly without hiding their stride."""
    vals=sorted(set(float(x) for x in values))
    def fmt(x):
        return str(int(x)).zfill(pad) if x.is_integer() else f'{x:g}'.replace('.','p')
    if len(vals)>2 and all(v.is_integer() for v in vals):
        step=vals[1]-vals[0]
        if all(b-a==step for a,b in zip(vals,vals[1:])):
            return f'{fmt(vals[0])}-{fmt(vals[-1])}'+(f'by{fmt(step)}' if step!=1 else '')
    return '_'.join(fmt(x) for x in vals)


def fingerprint(spec, meta):
    return hashlib.sha256(json.dumps([spec,meta],sort_keys=True,default=str).encode()).hexdigest()[:12]


def plot_filename(cfg,spec,meta,used):
    t=spec['type']; variable=str(meta.get('FCST_VAR',spec['variable']))
    level=str(meta.get('FCST_LEV',''))
    if variable.upper().startswith('PROB_MXUPHL25'):
        variable='MXUPHL25'; level='A24'
    else:
        match=re.fullmatch(r'(APCP|ASNOW|SNOD|WEASD)_(\d+)',variable,re.I)
        if match: variable=match[1]; level=f'A{int(match[2]):02d}'
        elif re.fullmatch(r'A\d+',level): level=f'A{int(level[1:]):02d}'
    if t=='vertprof': level='profile'
    obs=spec.get('observation') or meta.get('OBTYPE','')
    field='_'.join(token(x).lower() for x in (variable,level,obs) if str(x) not in ('','NA'))
    dates=spec.get('dates',cfg['dates']); by=dates['by']
    hours=date_hours(cfg,spec,meta)
    date_token=f'{by}'+(numbers(hours)+'z_' if hours else '')+f'{dates["start"]}-{dates["end"]}'
    parts=['verif_regional',spec['family'],'_'.join(spec['metrics']).lower() or 'roc',field,date_token]
    from ..configuration import integer_choices
    other='valid' if by=='init' else 'init'
    other_hours=integer_choices(spec.get(other+'_hours'))
    if other_hours: parts.append(('vhr' if other=='valid' else 'ihr')+numbers(other_hours))
    if meta.get('actual_leads'):
        from ush.configuration import forecast_schedule
        axis,_=forecast_schedule(spec.get('forecast_hours'))
        leads=meta['actual_leads']
        parts.append('fhr'+(f'{min(leads):02.0f}-{max(leads):02.0f}by{axis}' if axis else numbers(leads)))
    sym,num=parse_threshold(meta.get('FCST_THRESH','NA'))
    if sym is not None:
        a,b,_=conversion(meta,spec['appearance'])
        prefix={'>=':'ge','>':'gt','<=':'le','<':'lt','==':'eq','=':'eq','!=':'ne','':'eq'}[sym]
        parts.append(prefix+f'{num*a+b:.5g}'.replace('.','p'))
    obs_threshold=distinct_observation_threshold(meta,spec['appearance'])
    if obs_threshold:
        sym,_,label=obs_threshold
        prefix={'>=':'ge','>':'gt','<=':'le','<':'lt','==':'eq','=':'eq','!=':'ne','':'eq'}[sym]
        parts.append('obs_'+prefix+token(label[len(sym):].replace('.','p')))
    width=neighborhood_width(meta)
    if width is not None: parts.append(f'width{width}')
    if t=='nbrscale' and spec.get('neighborhood_widths'):
        from ..configuration import integer_choices
        parts.append('width'+numbers(integer_choices(spec['neighborhood_widths']),1))
    parts.append(t)
    region=meta.get('VX_MASK','')
    region=cfg.get('region_names',{}).get(region,{}).get('save_name',region)
    # STAT does not carry an unambiguous grid ID. Only use an explicitly
    # supplied grid, never infer it from the model or neighborhood width.
    parts.append('_'.join(token(x) for x in (spec.get('verification_grid'),region) if x))
    base='.'.join(parts)
    digest=fingerprint(spec,meta)
    # Rare requests differing only by other facets retain separate files.
    if len(base.encode())>225: base=base[:205]+'.'+digest
    if base in used: base+='.'+digest
    if base in used: raise ValueError(f'Duplicate plot request: {base}')
    used.add(base)
    return base
