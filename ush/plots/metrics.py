"""Metric definitions at the backend boundary, not inside renderers.

EVS averages SL1L2/VL1L2 partial moments before deriving metrics, sums CTC,
and averages already calculated NBRCNT/PSTD scores. Native implementations
preserve those conventions. METcalcpy is an explicit alternate backend for
compatible scalar/categorical calculations on preaggregated sufficient stats.
"""
import importlib
import math
import warnings
import numpy as np

COUNTS = ('FY_OY', 'FY_ON', 'FN_OY', 'FN_ON')
SCALAR = ('FBAR', 'OBAR', 'FOBAR', 'FFBAR', 'OOBAR', 'MAE')
VECTOR = ('UFBAR','VFBAR','UOBAR','VOBAR','UVFOBAR','UVFFBAR','UVOOBAR')
ALIASES = {'GSS':'ETS','TS':'CSI','PODY':'POD','HRATE':'POD','SRATIO':'SR','FARATIO':'FAR',
           'FARATE':'POFD','HK':'TSS','PSS':'TSS','PR_CORR':'PCOR','ROC_AREA':'ROC_AUC',
           'BS':'BRIER','BASER':'ORATE','ACCURACY':'ACCURACY'}
METRIC_TYPES = {
    'SL1L2': 'RMSE BCRMSE ME MAE FBAR OBAR MSE RSD PCOR MSESS RMSE_MD RMSE_PV',
    'VL1L2': 'RMSE BCRMSE ME FBAR OBAR RSD PCOR MSESS RMSE_MD RMSE_PV',
    'SAL1L2': 'ACC', 'VAL1L2': 'ACC',
    'VCNT': 'ME RSD FBAR OBAR SPEED_ERR DIR_ERR RMSVE VDIFF_SPEED VDIFF_DIR FBAR_SPEED FBAR_DIR OBAR_SPEED OBAR_DIR',
    'CTC': 'CSI ETS POD PODN POFD FAR SR FBIAS ORATE FRATE TSS HSS ACCURACY',
    'NBRCTC': 'CSI ETS POD PODN POFD FAR SR FBIAS ORATE FRATE TSS HSS ACCURACY',
    'NBRCNT': 'FSS AFSS UFSS FBS ORATE FRATE',
    'PSTD': 'ROC_AUC BRIER BSS BSS_SMPL',
    'CNT': 'RMSE BCRMSE ME MAE FBAR OBAR MSE PCOR',
    'CTS': 'CSI ETS POD PODN POFD FAR SR FBIAS ORATE FRATE TSS HSS ACCURACY',
}
METRIC_TYPES = {k:set(v.split()) for k,v in METRIC_TYPES.items()}


def canonical(metric):
    return ALIASES.get(str(metric).upper(), str(metric).upper())


def line_types(metric):
    return [k for k, v in METRIC_TYPES.items() if canonical(metric) in v]


def ratio(a,b):
    return a/b if np.isfinite(b) and b != 0 else np.nan


def root(a):
    # Tiny negative residuals may arise from cancellation in partial moments.
    return math.sqrt(max(0., a)) if np.isfinite(a) and a >= -1e-10 else np.nan


def native(s, kind, metric):
    m = canonical(metric)
    if m not in METRIC_TYPES.get(kind, set()):
        raise ValueError(f'{m} is not supported for {kind}')
    if kind in ('CTC','NBRCTC'):
        a,b,c,d = (s[k] for k in COUNTS)
        n = a+b+c+d
        chance = ratio((a+b)*(a+c),n)
        hc = ratio((a+b)*(a+c)+(c+d)*(b+d), n)
        return {'CSI':lambda:ratio(a,a+b+c), 'ETS':lambda:ratio(a-chance,a+b+c-chance),
                'POD':lambda:ratio(a,a+c),'PODN':lambda:ratio(d,b+d),'POFD':lambda:ratio(b,b+d),
                'FAR':lambda:ratio(b,a+b),'SR':lambda:ratio(a,a+b),'FBIAS':lambda:ratio(a+b,a+c),
                'ORATE':lambda:ratio(a+c,n),'FRATE':lambda:ratio(a+b,n),
                'TSS':lambda:ratio(a*d-b*c,(a+c)*(b+d)), 'HSS':lambda:ratio(a+d-hc,n-hc),
                'ACCURACY':lambda:ratio(a+d,n)}[m]()
    if kind in ('SL1L2','VL1L2'):
        if kind == 'SL1L2':
            f,o,fo,ff,oo = (s[k] for k in SCALAR[:5])
            vf,vo,cov = ff-f*f,oo-o*o,fo-f*o
            md = abs(f-o)
        else:
            uf,vf_,uo,vo_,fo,ff,oo = (s[k] for k in VECTOR)
            f,o = root(ff),root(oo)
            vf,vo,cov = ff-uf*uf-vf_*vf_,oo-uo*uo-vo_*vo_,fo-uf*uo-vf_*vo_
            md = root((uf-uo)**2+(vf_-vo_)**2)
        mse = ff+oo-2*fo
        return {'RMSE':lambda:root(mse),'BCRMSE':lambda:root(vf+vo-2*cov),
                'ME':lambda:f-o,'MAE':lambda:s['MAE'],'FBAR':lambda:f,'OBAR':lambda:o,
                'MSE':lambda:mse,'RSD':lambda:ratio(root(vf),root(vo)),
                'PCOR':lambda:ratio(cov,root(vf)*root(vo)), 'MSESS':lambda:1-ratio(mse,vo),
                'RMSE_MD':lambda:md,'RMSE_PV':lambda:root(vf+vo-2*cov)}[m]()
    if kind == 'SAL1L2':
        f,o,fo,ff,oo = (s[k] for k in ('FABAR','OABAR','FOABAR','FFABAR','OOABAR'))
        return ratio(fo-f*o, root(ff-f*f)*root(oo-o*o))
    if kind == 'VAL1L2':
        return ratio(s['UVFOABAR'],root(s['UVFFABAR'])*root(s['UVOOBAR']))
    if kind == 'VCNT':
        if m == 'ME': return s['FBAR']-s['OBAR']
        if m == 'RSD': return ratio(s['FSTDEV'],s['OSTDEV'])
        if m == 'FBAR_DIR': return s['FDIR']
        if m == 'OBAR_DIR': return s['ODIR']
    if kind == 'NBRCNT':
        return s[{'ORATE':'O_RATE','FRATE':'F_RATE'}.get(m,m)]
    if kind == 'CNT':
        if m == 'BCRMSE': return root(s['BCMSE'])
        if m == 'PCOR': return s['PR_CORR']
    if kind == 'CTS':
        if m == 'SR': return 1-s['FAR']
        return s[{'POD':'PODY','ETS':'GSS','TSS':'HK','ORATE':'BASER','FRATE':'FMEAN','ACCURACY':'ACC'}.get(m,m)]
    return s[m]


# Keep the adapter deliberately narrow: upstream sample-corrected standard
# deviations and vector-wind definitions need a parity check before use.
METCALC = {
    'SL1L2': {m:m.lower() for m in ('RMSE','ME','MAE','FBAR','OBAR','MSE','BCRMSE')},
    'CTC': {'CSI':'csi','ETS':'gss','POD':'pody','PODN':'podn','POFD':'pofd','FAR':'far','FBIAS':'fbias','HSS':'hss','TSS':'hk','ACCURACY':'acc'},
}


def calculate(s, kind, metric, backend='native'):
    if backend == 'native':
        return native(s, kind, metric)
    if backend != 'metcalcpy':
        raise ValueError(f'Unknown metric backend: {backend}')
    kind = 'CTC' if kind == 'NBRCTC' else kind
    name = METCALC.get(kind, {}).get(canonical(metric))
    if not name:
        raise ValueError(f'METcalcpy adapter not yet validated for {kind}/{metric}; select metric_backend: native')
    try:
        module = importlib.import_module('metcalcpy.util.'+kind.lower()+'_statistics')
        func = getattr(module, 'calculate_'+name)
    except (ImportError, AttributeError) as exc:
        raise ValueError(f'METcalcpy function {kind}/{name} unavailable in this environment') from exc
    keys = ['TOTAL'] + list(SCALAR if kind == 'SL1L2' else COUNTS)
    values = np.array([[s[k] for k in keys]], dtype=float)
    with warnings.catch_warnings():
        result = func(values, np.array([k.lower() for k in keys]))
    return float(result) if result is not None else np.nan
