"""Plot-specific dimension/facet requirements and preparation, not rendering."""
import pandas as pd
import numpy as np
from .configuration import merge, choices, plot_models
from .metrics import canonical, line_types
from .selection import select, parse_threshold, time_slots
from .equalization import equalize
from .aggregation import aggregate, roc
from .normalization import normalize_precipitation, normalize_snowfall, normalize_mslp

PAIRS = {'BCRMSE_ME':['BCRMSE','ME'], 'FBAR_OBAR':['FBAR','OBAR'], 'ORATE_FRATE':['FRATE','ORATE'],
         'BASER_FRATE':['FRATE','ORATE'], 'FBAR_OBAR_SPEED':['FBAR_SPEED','OBAR_SPEED'],
         'FBAR_OBAR_DIR':['FBAR_DIR','OBAR_DIR']}

DIMENSIONS = {'fhrmean':'LEAD_HOURS','vhrmean':'VALID_HOUR','timeseries':'VALID',
              'threshmean':'THRESHOLD','vertprof':'PRESSURE','perfdiag':'THRESHOLD',
              'nbrscale':'NBR_WIDTH','roc':'ROC_GROUP'}
COMMON_X = {'vhrmean','threshmean','vertprof','perfdiag','nbrscale'}
FACETS = ['FCST_VAR','OBS_VAR','FCST_UNITS','OBS_UNITS','FCST_LEV','OBS_LEV','OBTYPE','VX_MASK',
          'INTERP_MTHD','INTERP_PNTS','FCST_THRESH','OBS_THRESH','COV_THRESH','ALPHA']


def requests(cfg):
    """Expand variables/metrics, leave discovery-dependent facets to preparation."""
    for number, item in enumerate(cfg['plots'], 1):
        spec = merge(cfg.get('selection',{}), item)
        spec['processing'] = merge(cfg['processing'], item.get('processing',{}))
        spec['appearance'] = merge(cfg['appearance'], item.get('appearance',{}))
        for variable in choices(spec['variables']):
            metrics = ['SR','POD'] if spec['type']=='perfdiag' else [] if spec['type']=='roc' else [canonical(m) for m in choices(spec['metrics'])]
            # Standard figures use one metric, diagrams use a paired score.
            for group in ([metrics] if spec['type'] in ('perfdiag','roc') else [PAIRS.get(m,[m]) for m in metrics]):
                yield dict(spec, request_number=number, variable=('Prob_MXUPHL25_A24_geHWT' if spec['family']=='severe' and str(variable).upper()=='SSPF' else str(variable)), metrics=group)


def candidate_types(spec):
    kind = spec.get('line_type')
    if spec['variable'].upper()=='PTYPE' and (not kind or kind.upper()=='MCTC'):
        if not all('CTC' in line_types(m) for m in spec['metrics']) or spec['type'] in ('roc','nbrscale','vertprof'):
            raise ValueError('PTYPE requires categorical metrics and a compatible plot type')
        return ['MCTC']
    if spec['type']=='roc':
        if kind and kind.upper()!='PCT': raise ValueError('ROC requires PCT records')
        return ['PCT']
    types = [t for t in line_types(spec['metrics'][0]) if all(t in line_types(m) for m in spec['metrics'])]
    # Named vector-wind fields use vector partial sums, not scalar moments.
    # Reject explicit scalar selection before opening any archives.
    if spec['family']=='grid2obs' and spec['variable'].upper() in ('UGRD_VGRD','UGRD_VGRD10M'):
        if 'VL1L2' in types:
            types=['VL1L2']
    if kind:
        if kind.upper() not in types:
            raise ValueError(f'{spec["variable"]} / {spec["metrics"]} cannot use {kind}; supported line types: {types}. Omit line_type to infer it.')
        return [kind.upper()]
    if spec['type']=='nbrscale':
        types = [t for t in types if t.startswith('NBR')]
    if spec['family'] in ('radar','severe'):
        types = sorted(types,key=lambda x:not x.startswith('NBR'))
    if not types: raise ValueError(f'No line type supports {spec["metrics"]}')
    return types


def time_coverage(frame, cfg, spec, stage):
    """Report missing requested time slots without filling or dropping data."""
    dates=spec.get('dates',cfg['dates'])
    expected=set(time_slots(dates,spec,sorted(frame[dates['by'].upper()+'_HOUR'].unique())))
    if not expected: return
    print(f'  Time-series coverage ({stage}): {len(expected)} requested time slots',flush=True)
    for ident in cfg['datasets']:
        found=set(pd.to_datetime(frame.loc[frame.DATASET_ID==ident,'X']))
        missing=sorted(expected-found)
        preview=', '.join(x.strftime('%Y%m%d_%HZ') for x in missing[:8])
        if len(missing)>8: preview+=f', ... (+{len(missing)-8})'
        print(f'    {ident}: {len(expected & found)}/{len(expected)} slots'+(f'; missing {preview}' if missing else ''),flush=True)


def prepare_figures(data, cfg, spec):
    cfg = dict(cfg, datasets={k:cfg['datasets'][k] for k in plot_models(cfg,spec)})
    data = data[data.DATASET_ID.isin(cfg['datasets'])]
    selected = None
    candidates=[]
    for kind in candidate_types(spec):
        subset = select(data, cfg, spec, spec['variable'], kind)
        missing=set(cfg['datasets'])-set(subset.DATASET_ID)
        candidates.append(f'{kind}: missing {sorted(missing)}')
        if not subset.empty and not missing:
            selected = subset
            break
    if selected is None:
        raise ValueError(f'No data for {spec["family"]}/{spec["variable"]}/{spec["metrics"]}; available line types: {sorted(data.LINE_TYPE.unique())}; after selection: {"; ".join(candidates)}')
    selected = normalize_precipitation(selected, spec['family'])
    selected = normalize_snowfall(selected, spec['family'])
    selected = normalize_mslp(selected, spec, kind)
    original_kind=kind
    if kind=='MCTC': kind='CTC'
    # Missing/invalid records should not participate in equalization.
    selected = selected[selected.TOTAL.gt(0)].copy()
    for c in ('FCST_THRESH','OBS_THRESH'):
        # Canonicalize equivalent symbolic and numeric spellings for case keys.
        def canonical_thresh(value):
            sym,num = parse_threshold(value)
            return f'{sym}{num:.12g}' if sym is not None else value
        selected[c] = selected[c].map(canonical_thresh)
    t = spec['type']
    dimension = DIMENSIONS[t]
    if t == 'timeseries':
        dimension = spec.get('dates',cfg['dates'])['by'].upper()
    if t == 'vhrmean':
        hour_axis = spec.get('hour_axis', 'valid')
        if hour_axis not in ('init','valid'):
            raise ValueError('hour_axis must be valid or init')
        dimension = hour_axis.upper() + '_HOUR'
    if t in ('threshmean','perfdiag'):
        pairs = selected.FCST_THRESH.map(parse_threshold)
        selected['THRESHOLD'] = pairs.map(lambda p:p[1])
        selected['THRESHOLD_OP'] = pairs.map(lambda p:p[0])
        selected['OBS_THRESHOLD_OP'] = selected.OBS_THRESH.map(lambda p:parse_threshold(p)[0] or str(p))
        operators = selected[['THRESHOLD_OP','OBS_THRESHOLD_OP']].drop_duplicates()
        if len(operators)>1:
            print(f'  {spec["variable"]}: separate {t} figures for {len(operators)} forecast/observation threshold-operator combinations',flush=True)
    elif t=='roc':
        selected['ROC_GROUP'] = 0
    elif t=='nbrscale':
        if kind not in ('NBRCNT','NBRCTC'):
            raise ValueError('nbrscale requires neighborhood records')
        if spec.get('neighborhood_units','gridpoints') not in ('gridpoints','km'):
            raise ValueError('neighborhood_units must be gridpoints or km')
        if spec.get('neighborhood_units')=='km':
            spacing = float(spec.get('grid_spacing_km',0))
            if not np.isfinite(spacing) or spacing<=0:
                raise ValueError('km neighborhood widths require a positive grid_spacing_km for the shared verification grid')
    selected['X'] = selected[dimension]
    if not selected.X.notna().all():
        selected = selected.loc[selected.X.notna()]
    if selected.empty:
        raise ValueError(f'No valid {dimension} coordinates for {spec["variable"]}')
    facets = FACETS.copy()
    if t=='vertprof':
        facets = [x for x in facets if x not in ('FCST_LEV','OBS_LEV')]
    if t in ('threshmean','perfdiag'):
        facets = [x for x in facets if x not in ('FCST_THRESH','OBS_THRESH')]
        facets += ['THRESHOLD_OP','OBS_THRESHOLD_OP']
    if t=='nbrscale':
        facets.remove('INTERP_PNTS')
    # For non-lead plots, never silently pool different forecast leads unless
    # the developer explicitly requests a forecast-hour selection.
    if t!='fhrmean' and not spec.get('forecast_hours'):
        facets.append('LEAD_HOURS')
    # FHR and time-series EVS use selected cycles together. For vhrmean retain
    # all requested valid hours, not only dates where data are present.
    for key, frame in selected.groupby(facets, dropna=False, sort=True):
        meta = dict(zip(facets,key))
        if t in ('perfdiag','threshmean') and frame.groupby('X').OBS_THRESH.nunique().max()>1:
            raise ValueError('Multiple observation thresholds per forecast threshold; refine obs_thresholds')
        if t=='vertprof' and frame.groupby('X').FCST_LEV.nunique().max()>1:
            raise ValueError('Multiple forecast levels per observation pressure; refine levels')
        print(f'  {t} {spec["variable"]} {kind} {meta.get("VX_MASK")}: {len(frame)} records')
        missing=set(cfg['datasets'])-set(frame.DATASET_ID)
        if missing:
            print(f'  Metadata group missing {sorted(missing)}: {meta}',flush=True)
            # Show which metadata actually survived selection for each missing model.
            for ident in sorted(missing):
                variants=selected.loc[selected.DATASET_ID==ident,facets].drop_duplicates()
                print(f'    {ident} retained metadata (up to 5 of {len(variants)} groups): {variants.head(5).to_dict("records")}',flush=True)
            raise ValueError('Selected records fall into different metadata groups; see metadata differences above (plot inspect can help)')
        processing = spec['processing']
        # Keep incomplete moments out of case matching, too.
        from .metrics import SCALAR, VECTOR, COUNTS
        required = {'SL1L2':list(SCALAR[:5]),'VL1L2':list(VECTOR), 'CTC':list(COUNTS),'NBRCTC':list(COUNTS),
                    'SAL1L2':['FABAR','OABAR','FOABAR','FFABAR','OOABAR'], 'VAL1L2':['UVFOABAR','UVFFABAR','UVOOABAR']}.get(kind,[])
        if 'MAE' in spec['metrics'] and kind=='SL1L2': required += ['MAE']
        frame = frame.dropna(subset=required)
        if t=='timeseries': time_coverage(frame,cfg,spec,'before equalization')
        before=len(frame)
        frame = equalize(frame, list(cfg['datasets']), processing['equalization']['enabled'], t in COMMON_X)
        if processing['equalization']['enabled']:
            print(f'  Equalization retained {len(frame):,}/{before:,} records',flush=True)
            if t=='timeseries': time_coverage(frame,cfg,spec,'after equalization')
        if t=='roc':
            if processing.get('aggregation') not in ('evs','pooled'):
                raise ValueError('ROC uses pooled probability bin counts')
            if processing.get('confidence_intervals',{}).get('enabled'):
                raise ValueError('ROC confidence intervals are not supported; disable them for this plot')
            result = roc(frame)
        else:
            if t=='perfdiag' and processing.get('confidence_intervals',{}).get('enabled'):
                raise ValueError('Performance diagram confidence intervals are not supported; disable them for this plot')
            result = aggregate(frame,kind,spec['metrics'],processing)
        meta['line_type'] = kind
        meta['source_line_type'] = original_kind
        if t=='nbrscale' and spec.get('neighborhood_units')=='km':
            meta['grid_spacing_km'] = spacing
        date_axis=spec.get('dates',cfg['dates'])['by'].upper()
        meta['actual_dates'] = [str(frame[date_axis].min()), str(frame[date_axis].max())]
        meta['actual_init_hours'] = sorted(int(x) for x in frame.INIT_HOUR.unique())
        meta['actual_valid_hours'] = sorted(int(x) for x in frame.VALID_HOUR.unique())
        meta['actual_leads'] = sorted(float(x) for x in frame.LEAD_HOURS.unique())
        from ush.configuration import forecast_schedule
        axis,_ = forecast_schedule(spec.get('forecast_hours'))
        if axis:
            meta['actual_forecast_schedule'] = {
                str(int(h)): sorted(float(x) for x in group.LEAD_HOURS.unique())
                for h,group in frame.groupby(axis.upper()+'_HOUR')}
        yield result, meta
