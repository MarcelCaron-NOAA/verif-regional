"""EVS-style unit conversions and human-readable figure labels."""
from datetime import datetime
from ..selection import parse_threshold
from ..configuration import integer_choices
from ..normalization import precipitation_unit
import re
import math

NAMES={'RMSE':'Root Mean Square Error','BCRMSE':'Bias-Corrected Root Mean Square Error','ME':'Mean Error (Bias)',
       'MAE':'Mean Absolute Error','FBAR':'Forecast Mean','OBAR':'Observation Mean','CSI':'Critical Success Index',
       'ETS':'Equitable Threat Score','FSS':'Fractions Skill Score','AFSS':'Asymptotic Fractions Skill Score',
       'UFSS':'Uniform Fractions Skill Score','POD':'Probability of Detection','POFD':'Probability of False Detection',
       'FAR':'False Alarm Ratio','SR':'Success Ratio (1-FAR)','FBIAS':'Frequency Bias','HSS':'Heidke Skill Score',
       'TSS':'True Skill Score','ACC':'Anomaly Correlation Coefficient','PCOR':'Pattern Correlation',
       'BRIER':'Brier Score','BSS':'Brier Skill Score','ROC_AUC':'Area Under the ROC Curve','RSD':'Ratio of the Standard Deviation'}
ABSOLUTE={'FBAR','OBAR','FBAR_SPEED','OBAR_SPEED'}
DIFFERENCES={'ME','RMSE','BCRMSE','MAE','RMSE_MD','RMSE_PV','RMSVE','SPEED_ERR','VDIFF_SPEED'}


def conversion(meta, appearance):
    unit = str(meta.get('FCST_UNITS',''))
    if unit in ('NA','-'): unit=''
    var=str(meta.get('FCST_VAR','')).upper(); obs=str(meta.get('OBS_VAR','')).upper()
    if var.startswith('PROB_MXUPHL'): unit='decimal'
    if not appearance.get('unit_conversion',True) or obs=='HPBL' or (var=='HGT' and obs=='HGT'):
        return 1.,0.,unit
    unit=precipitation_unit(var, unit)
    if var=='HGT' and obs=='CEILING' and unit in ('m','gpm'): unit='gpm'
    if any(k in var for k in ('WEASD','SNOD','ASNOW')) and unit=='m': unit='m_snow'
    return {'kg/m^2':(1/25.4,0.,'in'),'K':(1.8,-459.67,'F'),'C':(1.8,32.,'F'),
            'm/s':(1.94384449412,0.,'kt'),'gpm':(1/304.8,0.,'kft'),'m':(1/1609.34,0.,'mi'),
            'm_snow':(39.3701,0.,'in'),'decimal':(100.,0.,'%')}.get(unit,(1.,0.,unit))


def metric_values(metric, values, meta, appearance):
    a,b,unit=conversion(meta,appearance)
    if metric in ABSOLUTE: return values*a+b,unit
    if metric in DIFFERENCES: return values*abs(a),unit
    if metric in ('DIR_ERR','VDIFF_DIR','FBAR_DIR','OBAR_DIR'): return values,'deg'
    if metric=='MSE': return values*a*a,unit+'²' if unit else ''
    return values,''


# EVS rounds threshold labels (not the statistical values) to these display
# precisions. Extra digits are retained when a custom selection would otherwise
# have duplicate labels.
THRESHOLD_PRECISION={'in':2,'kft':2,'mi':2,'F':0,'kt':0,'%':0}
VAR_UNIT_METRICS=ABSOLUTE | DIFFERENCES | {'DIR_ERR','VDIFF_DIR','FBAR_DIR','OBAR_DIR'}


def threshold_labels(xs,meta,appearance):
    a,b,unit=conversion(meta,appearance)
    if meta.get('FCST_VAR')=='PTYPE':
        return [{1:'Rain',2:'Snow',3:'Freezing Rain',4:'Ice Pellets'}.get(x,str(x)) for x in xs]
    symbol=meta.get('THRESHOLD_OP','')
    converted=[x*a+b for x in xs]
    if (a,b)!=(1.,0.) and unit in THRESHOLD_PRECISION:
        precision=THRESHOLD_PRECISION[unit]
        while precision<15 and len(set(round(x,precision) for x in converted))<len(set(converted)):
            precision+=1
        vals=[round(x,precision) for x in converted]
        # Keep a decimal for kft, consistent with EVS's ceiling labels.
        def fmt(x):
            text=f'{0. if x==0 else x:.{precision}f}'
            if '.' in text: text=text.rstrip('0').rstrip('.')
            return text+'.0' if unit=='kft' and '.' not in text else text
        return [symbol+fmt(x) for x in vals]
    return [f'{symbol}{x:.12g}' for x in converted]


def distinct_observation_threshold(meta, appearance):
    """A fixed observation threshold not conveyed by the forecast threshold."""
    sym,num=parse_threshold(meta.get('OBS_THRESH','NA'))
    if sym is None:
        return None
    fcst_sym,fcst_num=parse_threshold(meta.get('FCST_THRESH','NA'))
    if (sym,num)==(fcst_sym,fcst_num):
        return None
    # Use the physical observation units, not the score's units or a
    # forecast probability field's display conversion.
    obs_meta=dict(meta)
    obs_meta['FCST_UNITS']=meta.get('OBS_UNITS',meta.get('FCST_UNITS',''))
    if str(meta.get('FCST_VAR','')).startswith('Prob_') or obs_meta['FCST_UNITS']!=meta.get('FCST_UNITS'):
        obs_meta['FCST_VAR']=meta.get('OBS_VAR',meta.get('FCST_VAR',''))
    _,_,unit=conversion(obs_meta,appearance)
    label=threshold_labels([num],dict(obs_meta,THRESHOLD_OP=sym),appearance)[0]
    return sym,unit,label


def field_name(cfg,spec,meta):
    var=str(meta.get('FCST_VAR',spec['variable'])).upper()
    obs=str(meta.get('OBS_VAR','')).upper()
    names=cfg.get('variable_names',{})
    if var=='HGT' and (obs=='CEILING' or (str(spec.get('observation','')).lower()=='metar'
                                          and str(meta.get('FCST_LEV','')).upper() in ('L0','CEILING'))):
        return names.get('HGTCLDCEIL','Cloud Ceiling Height')
    if var=='UGRD_VGRD' and str(meta.get('FCST_LEV','')).upper()=='Z10': return '10-m Vector Wind'
    if var=='HGT' and obs=='HPBL': return names.get('HPBL','Planetary Boundary Layer Height')
    if var=='CAPE' and str(meta.get('FCST_LEV','')).upper() in ('L0','Z0'):
        return names.get('SBCAPE','Surface-Based Convective Available Potential Energy')
    return names.get(spec['variable'],names.get(meta.get('FCST_VAR'),spec['variable']))


def dependent_label(cfg,spec,meta):
    metrics=spec['metrics']
    units=[metric_values(m,0.,meta,spec['appearance'])[1] for m in metrics]
    if all(m in VAR_UNIT_METRICS for m in metrics) and len(set(units))==1:
        name=field_name(cfg,spec,meta)
        # EVS axis labels omit vertical qualifiers already in the title;
        # keep the 10-m/2-m qualifier when it is part of a named field.
        if name.startswith('Surface-Based '): name=name[len('Surface-Based '):]
        return f'{name} ({units[0] or "unitless"})'
    return ' and '.join(NAMES.get(m,m)+(f' ({u})' if u else '') for m,u in zip(metrics,units))


def nonnegative_field_metric(spec,meta):
    # Bounds only for known nonnegative absolute means; never constrain a
    # signed bias, and never assume all fields (e.g. temperature) are positive.
    var=str(meta.get('FCST_VAR',spec['variable'])).upper()
    return (var in ('CAPE','SBCAPE','MLCAPE','CAPESFC') and
            all(m in ('FBAR','OBAR') for m in spec['metrics']))


def hour_phrase(hours):
    """Compress consecutive UTC hours, using the EVS Z convention."""
    hours = sorted(set(int(h) for h in hours))
    groups = []
    for h in hours:
        if groups and h == groups[-1][-1] + 1:
            groups[-1].append(h)
        else:
            groups.append([h])
    labels = [f'{g[0]:02d}Z' if len(g) == 1 else f'{g[0]:02d}–{g[-1]:02d}Z' for g in groups]
    return ', '.join(labels[:-1]) + ' and ' + labels[-1] if len(labels) > 1 else ''.join(labels)


def date_hours(cfg, spec, meta):
    by = spec.get('dates', cfg['dates'])['by']
    # Older cached manifests may not have valid-hour metadata. Do not infer
    # it from the cross product of cycles and leads (not necessarily present).
    hours = meta.get('actual_'+by+'_hours')
    if hours is None:
        hours = integer_choices(spec.get(by+'_hours'))
    return hours


def model_label(dataset, cfg, spec, meta):
    """EVS-style lag suffix, evaluated for this plot's nominal init cycles."""
    label = dataset['label']
    shift = dataset.get('init_shift_hours', 0)
    if not shift or not dataset.get('auto_shift_label', False):
        return label
    by = spec.get('dates', cfg['dates'])['by']
    if by == 'init':
        hours = integer_choices(spec.get('init_hours')) or meta.get('actual_init_hours', [])
        # Retain nominal-cycle ordering (00Z,12Z becomes 21Z,09Z for -3h).
        shifted = list(dict.fromkeys((int(h) + shift) % 24 for h in hours))
        if shifted:
            groups = []
            for h in shifted:
                if groups and h == groups[-1][-1] + 1:
                    groups[-1].append(h)
                else:
                    groups.append([h])
            parts = [f'{g[0]:02d}Z' if len(g)==1 else f'{g[0]:02d}-{g[-1]:02d}Z' for g in groups]
            text = ', '.join(parts[:-1]) + ' & ' + parts[-1] if len(parts)>1 else parts[0]
            return f'{label} ({text})'
    return f'{label}{shift:+d}H'


def neighborhood_width(meta):
    if not str(meta.get('line_type','')).startswith('NBR'):
        return None
    try:
        width = math.sqrt(float(meta['INTERP_PNTS']))
        return int(width) if math.isfinite(width) and width.is_integer() else None
    except (KeyError, ValueError, TypeError):
        return None


def level_label(spec, meta, long):
    if spec['type']=='vertprof': return ''
    level=str(meta.get('FCST_LEV',''))
    variable=str(meta.get('FCST_VAR',spec['variable'])).upper()
    if variable.startswith('PROB_MXUPHL25'): return '24-h '
    if any(variable.startswith(v) for v in ('ASNOW','SNOD','WEASD')):
        # EVS's snowfall field definitions already contain the duration.
        if re.search(r'\b\d+[- ]h(?:our)?\b',long,re.I): return ''
        match=re.search(r'_(\d+)$',variable)
        return f'{int(match[1])}-h ' if match else ''
    if re.fullmatch(r'A\d+',level): return f'{int(level[1:])}-h '
    if re.fullmatch(r'P\d+',level): return f'{level[1:]} hPa '
    if level=='P90-0': return 'Mixed-Layer '
    if re.fullmatch(r'Z\d+',level):
        if level=='Z0':
            return '' if variable in ('MSLP','MSLET','MSLMA','PRMSL','HGT') or long.startswith('Surface-') else 'Surface '
        if long.startswith(level[1:]+'-m '): return ''
        return f'{level[1:]}-m '
    return ''


def title(cfg,spec,meta):
    t=spec['type']; variable=spec['variable']; names=cfg.get('variable_names',{})
    long=field_name(cfg,spec,meta)
    level=level_label(spec,meta,long)
    _,_,unit=conversion(meta,spec['appearance'])
    sym,num=parse_threshold(meta.get('FCST_THRESH','NA'))
    if sym is not None:
        threshold=threshold_labels([num],dict(meta,THRESHOLD_OP=sym),spec['appearance'])[0]+' '
        if meta.get('FCST_VAR')=='PTYPE': threshold=threshold_labels([num],meta,spec['appearance'])[0]+' '
    else: threshold=''
    first='Performance Diagram' if t=='perfdiag' else 'ROC Curve' if t=='roc' else ' and '.join(NAMES.get(m,m) for m in spec['metrics'])
    width=neighborhood_width(meta)
    if width is not None and t!='nbrscale': first+=f' (Width {width})'
    region=meta.get('VX_MASK','')
    domain=cfg.get('region_names',{}).get(region,{}).get('long_name',region)
    obs=str(spec.get('observation') or meta.get('OBTYPE',''))
    obs_name=cfg.get('observation_names',{}).get(obs.lower(),obs.upper())
    second=f'{level}{long} ({threshold}{unit or "unitless"}), {domain}, Validation: {obs_name}'
    obs_threshold=distinct_observation_threshold(meta,spec['appearance'])
    if obs_threshold:
        _,obs_unit,obs_label=obs_threshold
        second+=f', Obs {obs_label}'+(f' {obs_unit}' if obs_unit else '')
    dates=spec.get('dates',cfg['dates']); actual=meta.get('actual_dates')
    start=datetime.fromisoformat(actual[0]) if actual else datetime.strptime(str(dates['start']),'%Y%m%d')
    end=datetime.fromisoformat(actual[1]) if actual else datetime.strptime(str(dates['end']),'%Y%m%d')
    by=dates['by']; hours=hour_phrase(date_hours(cfg,spec,meta))
    third=f'{by.capitalize()}'+(f' {hours}' if hours else '')+f' {start:%d %b %Y} to {end:%d %b %Y}'
    leads=meta.get('actual_leads',[])
    from ush.configuration import forecast_schedule
    schedule_axis,_=forecast_schedule(spec.get('forecast_hours'))
    if leads and schedule_axis:
        third+=f', Forecast Hours {min(leads):g}–{max(leads):g} (vary by {schedule_axis} '+('cycle)' if schedule_axis=='init' else 'hour)')
    elif leads and t!='fhrmean':
        vals=[f'{x:.0f}' if float(x).is_integer() else f'{x:g}' for x in leads]
        lead_text=', '.join(vals)
        if len(vals)>2:
            increments=[b-a for a,b in zip(leads,leads[1:])]
            if len(set(increments))==1:
                lead_text=f'{vals[0]}–{vals[-1]} (every {increments[0]:g} h)'
        # For contiguous accumulation windows, report the full covered
        # interval, not just the first and last accumulation ending leads.
        # Never alter record selection or filename lead identifiers.
        duration=None
        field=str(meta.get('FCST_VAR',variable)).upper()
        if spec['family'] in ('precip','snowfall'):
            match=re.fullmatch(r'(?:APCP|ASNOW|WEASD|SNOD)_A?(\d+)',field)
            if not match and field in ('APCP','ASNOW','WEASD','SNOD'):
                match=re.fullmatch(r'A(\d+)',str(meta.get('OBS_LEV',meta.get('FCST_LEV',''))).upper())
            if match: duration=int(match[1])
        if (duration and len(leads)>1 and leads[0]>=duration and
                all(b-a==duration for a,b in zip(leads,leads[1:]))):
            lead_text=f'{leads[0]:g}–{leads[-1]:g} (coverage {leads[0]-duration:g}–{leads[-1]:g})'
        third+=', Forecast Hour'+('s' if len(vals)>1 else '')+' '+lead_text
    other='valid' if by=='init' else 'init'
    other_hours=integer_choices(spec.get(other+'_hours'))
    if other_hours:
        third+=f', {other.capitalize()} Hours {hour_phrase(other_hours)}'
    return '\n'.join((first,second,third))
