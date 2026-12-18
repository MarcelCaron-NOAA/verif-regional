"""Aggregation and counts are separate from the graphical presentation."""
import numpy as np
import pandas as pd
from .metrics import calculate, COUNTS, canonical


def event_count(group, kind):
    if kind in ('CTC','NBRCTC'):
        events = group.FY_OY + group.FN_OY > 0
    elif kind == 'NBRCNT':
        events = group.O_RATE * group.TOTAL > 0
    elif kind == 'PSTD' and 'BASER' in group:
        if group.BASER.isna().any(): return None
        events=group.BASER * group.TOTAL > 0
    elif kind == 'PCT':
        events = group[[c for c in group if c.startswith('OY_')]].sum(axis=1) > 0
    else:
        return None
    # Count distinct forecast cases with at least one observed event.
    # A case may have more than one input row in other aggregations.
    return len(group.loc[events, ['INIT','VALID','LEAD_HOURS']].drop_duplicates())


def reduce_rows(g, kind, method):
    numeric = g.select_dtypes(include='number')
    if kind in ('CTC','NBRCTC'):
        return numeric[list(COUNTS)+['TOTAL']].sum(min_count=1)
    if method == 'pooled':
        if kind not in ('SL1L2','SAL1L2','VL1L2','VAL1L2'):
            raise ValueError(f'Pooled aggregation is not implemented for {kind}; use evs or case_mean')
        weights = g.TOTAL
        # Do not fill missing moments with zero; each moment uses its own
        # finite mask. Core moment groups are checked together below.
        result = numeric.mul(weights, axis=0).sum(min_count=1)/numeric.notna().mul(weights,axis=0).sum()
        result['TOTAL'] = weights.sum()
        return result
    if method == 'evs':
        return numeric.mean()
    raise ValueError(f'Unknown aggregation method: {method}')


def bootstrap_bounds(group, kind, metric, method, backend, options):
    """Percentile intervals from forecast-case resampling, not gridpoint resampling.

    The estimator is exactly the requested aggregation method. Resampling
    weights avoid materializing thousands of full copies of the input frame.
    """
    n = len(group)
    minimum = int(options.get('min_samples', 30))
    repetitions = int(options.get('repetitions', 5000))
    level = float(options.get('level', .95))
    if minimum < 2 or repetitions < 2 or not 0 < level < 1:
        raise ValueError('Invalid confidence_intervals: require min_samples>=2, repetitions>=2, 0<level<1')
    if n < minimum:
        return np.nan, np.nan
    rng = np.random.default_rng(int(options.get('seed', 0)))
    if method == 'case_mean':
        vals = np.array([calculate(r,kind,metric,backend) for _,r in group.iterrows()])
    else:
        numeric = group.select_dtypes(include='number')
        # Only include the sufficient statistics or scores, not metadata.
        numeric = numeric.drop(columns=['X','LEAD_HOURS','INIT_HOUR','VALID_HOUR','INTERP_PNTS','NBR_WIDTH','PRESSURE','THRESHOLD','ROC_GROUP'],errors='ignore')
        matrix = numeric.to_numpy(float)
        finite = np.isfinite(matrix)
        matrix = np.where(finite,matrix,0.)
        weights = group.TOTAL.to_numpy(float) if method=='pooled' and kind not in ('CTC','NBRCTC') else np.ones(n)
    scores=[]
    for _ in range(repetitions):
        idx=rng.integers(0,n,n)
        if method=='case_mean':
            sample=vals[idx]; sample=sample[np.isfinite(sample)]
            scores.append(sample.mean() if len(sample) else np.nan)
            continue
        resampled=np.bincount(idx,minlength=n)
        counts=resampled*weights
        sums=counts@matrix
        if kind not in ('CTC','NBRCTC'):
            denom=counts@finite
            sums=np.divide(sums,denom,out=np.full_like(sums,np.nan),where=denom>0)
        if method=='pooled' and kind not in ('CTC','NBRCTC'):
            sums[numeric.columns.get_loc('TOTAL')]=counts.sum()
        scores.append(calculate(pd.Series(sums,index=numeric.columns),kind,metric,backend))
    scores=np.array(scores); scores=scores[np.isfinite(scores)]
    if len(scores)<max(2,repetitions//2):
        return np.nan,np.nan
    return tuple(np.quantile(scores,[(1-level)/2,(1+level)/2]))


def aggregate(df, kind, metrics, processing):
    method = processing.get('aggregation','evs')
    backend = processing.get('metric_backend','native')
    if method not in ('evs','pooled','case_mean'):
        raise ValueError(f'Unknown aggregation method: {method}')
    ci = processing.get('confidence_intervals',{})
    rows = []
    for (dataset,x), group in df.groupby(['DATASET_ID','X'], sort=True):
        group = group[group.TOTAL.gt(0)]
        if group.empty:
            continue
        # Exclude incomplete sufficient-statistic rows as a whole, not each
        # moment independently (would corrupt derived metrics).
        required = {'SL1L2':['FBAR','OBAR','FOBAR','FFBAR','OOBAR'],
                    'VL1L2':['UFBAR','VFBAR','UOBAR','VOBAR','UVFOBAR','UVFFBAR','UVOOBAR'],
                    'SAL1L2':['FABAR','OABAR','FOABAR','FFABAR','OOABAR'],
                    'VAL1L2':['UVFOABAR','UVFFABAR','UVOOABAR'],
                    'CTC':list(COUNTS),'NBRCTC':list(COUNTS)}.get(kind,[])
        group = group.dropna(subset=required)
        if group.empty: continue
        count = len(group[['INIT','VALID','LEAD_HOURS']].drop_duplicates())
        base = dict(DATASET_ID=dataset,X=x,FORECAST_COUNT=count,
                    EVENT_COUNT=event_count(group,kind),MATCHED_PAIRS=group.TOTAL.sum())
        if method != 'case_mean':
            s = reduce_rows(group,kind,method)
        for metric in metrics:
            if method == 'case_mean':
                scores = pd.Series([calculate(r,kind,metric,backend) for _,r in group.iterrows()],dtype=float)
                value = scores.mean()
                finite = int(scores.notna().sum())
            else:
                value = calculate(s,kind,metric,backend)
                finite = None
            lo,hi = bootstrap_bounds(group,kind,metric,method,backend,ci) if ci.get('enabled') else (np.nan,np.nan)
            rows.append(dict(base,METRIC=canonical(metric),VALUE=value,FINITE_CASE_SCORES=finite,CI_LOWER=lo,CI_UPPER=hi))
    if not rows or not any(np.isfinite(r['VALUE']) for r in rows):
        raise ValueError('No finite scores after aggregation')
    return pd.DataFrame(rows)


def roc(df):
    """Pool PCT bin counts, then derive cumulative hit and false alarm rates."""
    rows = []
    for dataset,g in df.groupby('DATASET_ID'):
        g = g[g.TOTAL.gt(0)]
        if g.empty: continue
        ns = g.N_THRESH.unique()
        if len(ns) != 1: raise ValueError('ROC requires identical probability bins')
        n = int(ns[0]); threshold_cols = [f'THRESH_{i}' for i in range(1,n+1)]
        if any(g[c].nunique(dropna=False)!=1 for c in threshold_cols):
            raise ValueError('ROC requires identical probability bin boundaries')
        thresholds = g[threshold_cols].iloc[0].to_numpy(float)
        if not np.isfinite(thresholds).all() or not np.all(np.diff(thresholds)>0):
            raise ValueError(f'{dataset}: ROC requires strictly increasing finite probability boundaries')
        if not np.isclose(thresholds[0],0.) or not np.isclose(thresholds[-1],1.):
            raise ValueError(f'{dataset}: ROC probability bins must span 0 to 1')
        event_bins=g[[f'OY_{i}' for i in range(1,n)]].to_numpy(float)
        nonevent_bins=g[[f'ON_{i}' for i in range(1,n)]].to_numpy(float)
        if not (np.isfinite(event_bins).all() and np.isfinite(nonevent_bins).all()) or (event_bins<0).any() or (nonevent_bins<0).any():
            raise ValueError(f'{dataset}: ROC probability-bin counts must be finite and nonnegative')
        if not np.allclose(event_bins.sum(axis=1)+nonevent_bins.sum(axis=1),g.TOTAL,rtol=0.,atol=1e-6):
            raise ValueError(f'{dataset}: ROC probability-bin counts do not sum to TOTAL')
        oy = event_bins.sum(axis=0)
        on = nonevent_bins.sum(axis=0)
        if oy.sum() <= 0 or on.sum() <= 0:
            raise ValueError(f'{dataset}: ROC needs both events and nonevents')
        print(f'  ROC {dataset}: {n-1} probability bins; lowest bin [{thresholds[0]:g}, {thresholds[1]:g}) contains {100*oy[0]/oy.sum():.1f}% of events and {100*on[0]/on.sum():.1f}% of nonevents',flush=True)
        events = event_count(g,'PCT')
        pairs = g.TOTAL.sum()
        oy_total, on_total = oy.sum(), on.sum()
        for i,t in enumerate(thresholds):
            rows.append(dict(DATASET_ID=dataset,X=t,POFD=on[i:].sum()/on_total,POD=oy[i:].sum()/oy_total,
                             FORECAST_COUNT=len(g),EVENT_COUNT=events,MATCHED_PAIRS=pairs))
    if not rows: raise ValueError('No ROC data')
    return pd.DataFrame(rows)
