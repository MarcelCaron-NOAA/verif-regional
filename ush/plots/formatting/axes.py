"""Stable, readable major/minor ticks for numeric and temporal axes."""
import math
from datetime import timezone
import numpy as np
import matplotlib.dates as mdates
from matplotlib.ticker import MaxNLocator, AutoMinorLocator, FixedLocator, FuncFormatter


def number(value):
    return format(0. if value == 0 else value,'.8g')


def tick_formatter(step):
    """Format according to tick spacing, without floating-point artifacts."""
    step=abs(float(step))
    if not np.isfinite(step) or step == 0:
        return FuncFormatter(lambda x,_: number(x))
    # 2.5, 0.025, etc. require one more decimal than their exponent.
    digits=max(0, -int(math.floor(math.log10(step))))
    while digits < 14 and not math.isclose(round(step,digits),step,rel_tol=1e-8,abs_tol=0.):
        digits+=1
    def fmt(x, _):
        if abs(x)<step*1e-8: x=0.
        if digits>8 or abs(x)>=1e9: return f'{x:.9g}'
        return f'{x:.{digits}f}'
    return FuncFormatter(fmt)


def metric_axis(ax, metric, values, cfg, orientation='y', nonnegative=False):
    vals = np.asarray(values,dtype=float); vals=vals[np.isfinite(vals)]
    if not vals.size: return
    rules = {}
    # Mathematical bounds do not imply a fixed axis range.
    if metric in ('CSI','POD','PODN','POFD','FAR','SR','FSS','AFSS','UFSS','ORATE','FRATE','ACCURACY','ROC_AUC'):
        rules = {'minimum':0.,'maximum':1.}
    elif metric in ('PCOR','ACC','TSS','HSS'):
        rules = {'minimum':-1.,'maximum':1.}
    elif metric in ('RMSE','BCRMSE','MAE','MSE','FBIAS','RSD','RMSVE') or nonnegative:
        rules = {'minimum':0.}
    rules.update(cfg.get('axis',{}))
    lo,hi=float(vals.min()),float(vals.max())
    if rules.get('include_zero', metric=='ME'):
        lo=min(0.,lo); hi=max(0.,hi)
    if rules.get('symmetric'):
        hi=max(abs(lo),abs(hi)); lo=-hi
    pad=(hi-lo)*.025 if hi!=lo else abs(lo)*.1 if lo else .01
    lo-=pad; hi+=pad
    if 'minimum' in rules: lo=float(rules['minimum']) if rules.get('lock_minimum') else max(lo,float(rules['minimum']))
    if 'maximum' in rules: hi=float(rules['maximum']) if rules.get('lock_maximum') else min(hi,float(rules['maximum']))
    if not lo<hi: raise ValueError(f'Invalid axis limits: {lo}, {hi}')
    axis=ax.yaxis if orientation=='y' else ax.xaxis
    setter=ax.set_ylim if orientation=='y' else ax.set_xlim
    # Anchor at zero, choose nice multiples; use fewer labels on short axes.
    length=(ax.get_position().height*ax.figure.get_figheight() if orientation=='y' else
            ax.get_position().width*ax.figure.get_figwidth())
    nbins=max(3,min(10,int(length*72/(40 if orientation=='y' else 75))))
    locator=MaxNLocator(nbins=nbins,steps=[1,2,2.5,3,5,10],min_n_ticks=3)
    ticks=locator.tick_values(lo,hi)
    step=float(ticks[1]-ticks[0])
    lo,hi=float(ticks[0]),float(ticks[-1])
    if 'minimum' in rules: lo=float(rules['minimum']) if rules.get('lock_minimum') else max(lo,float(rules['minimum']))
    if 'maximum' in rules: hi=float(rules['maximum']) if rules.get('lock_maximum') else min(hi,float(rules['maximum']))
    if not lo<hi: raise ValueError(f'Invalid axis limits: {lo}, {hi}')
    setter(lo,hi)
    # Fixed major locations preserve the chosen step after clamping bounds.
    axis.set_major_locator(FixedLocator(ticks[(ticks>=lo-step*1e-8)&(ticks<=hi+step*1e-8)]))
    axis.set_major_formatter(tick_formatter(step))
    normalized=step/10**math.floor(math.log10(abs(step)))
    # A restrained minor grid: 0.1 major -> 0.05 minor, 300 -> 100,
    # 250 -> 50. Keep the subdivisions on a round numerical scale.
    subdivisions=3 if math.isclose(normalized,3.,rel_tol=1e-8) else 5 if math.isclose(normalized,2.5,rel_tol=1e-8) else 2
    axis.set_minor_locator(AutoMinorLocator(subdivisions))


def discrete_axis(ax, xs, labels=None, orientation='x', max_labels=15, numeric_minor=False, fit_labels=False):
    axis=ax.xaxis if orientation=='x' else ax.yaxis
    xs=list(xs); stride=max(1,int(np.ceil(len(xs)/max_labels)))
    labels=labels or [number(x) for x in xs]
    major=xs[::stride]
    if fit_labels and orientation=='y' and len(xs)>1:
        # Log pressure coordinates compress near the surface. Thin on the
        # actual physical axis rather than at a constant pressure increment.
        positions=ax.transData.transform(np.column_stack((np.ones(len(xs)),xs)))[:,1]*72/ax.figure.dpi
        height=abs(positions[-1]-positions[0])
        font=ax.yaxis.get_ticklabels()[0].get_fontsize()
        gap=font*1.5
        if len(xs)>max_labels:
            gap=max(gap,height/max(1,max_labels-1))
        selected=[0]
        for i in range(1,len(xs)-1):
            if abs(positions[i]-positions[selected[-1]])>=gap and abs(positions[-1]-positions[i])>=gap:
                selected.append(i)
        selected.append(len(xs)-1)
        major=[xs[i] for i in selected]
        stride=1 if len(major)==len(xs) else 2
    elif fit_labels and len(xs)>1:
        # Neighborhood widths are actual, irregularly spaced coordinates.
        # Prefer every width when text fits; otherwise keep the endpoints
        # and thin the labels by physical distance, not list index.
        from matplotlib.textpath import TextPath
        font=ax.xaxis.get_ticklabels()[0].get_fontproperties()
        width=ax.figure.get_figwidth()*ax.get_position().width*72
        scale=width/(max(xs)-min(xs))*.98
        half=[TextPath((0,0),str(label),prop=font).get_extents().width/2+3
              for label in labels]
        selected=[0]
        for i in range(1,len(xs)-1):
            j=selected[-1]
            if (xs[i]-xs[j])*scale>=half[i]+half[j] and (xs[-1]-xs[i])*scale>=half[-1]+half[i]:
                selected.append(i)
        selected.append(len(xs)-1)
        major=[xs[i] for i in selected]
        stride=1 if len(major)==len(xs) else 2
    axis.set_major_locator(FixedLocator(major))
    lookup={float(x):str(label) for x,label in zip(xs,labels)}
    axis.set_major_formatter(FuncFormatter(lambda x,_:lookup.get(float(x),'')))
    minor=xs if stride>1 else []
    if numeric_minor and len(xs)>1:
        # A uniform fine scale for irregularly spaced thresholds; keep the
        # real threshold locations as major ticks, not interpolated labels.
        lo,hi=min(xs),max(xs)
        ticks=MaxNLocator(nbins=20,steps=[1,2,2.5,5,10]).tick_values(lo,hi)
        step=ticks[1]-ticks[0]
        minor=[x for x in ticks if lo<=x<=hi and min(abs(x-y) for y in major)>step*.025]
    axis.set_minor_locator(FixedLocator(minor))


def time_axis(ax, xs):
    """Label a subset of actual UTC slots, keep the intervening minor ticks."""
    ticks=mdates.date2num(xs)
    if not len(ticks): return
    font=ax.xaxis.get_ticklabels()[0].get_fontsize()
    width=ax.figure.get_figwidth()*ax.get_position().width*72
    max_labels=max(2,int(width/(font*7.5)))
    stride=max(1,int(math.ceil(len(ticks)/max_labels)))
    ax.xaxis.set_major_locator(FixedLocator(ticks[::stride]))
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%HZ %m/%d',tz=timezone.utc))
    # Bound very long time series to avoid generating thousands of ticks.
    minor_stride=max(1,int(math.ceil(len(ticks)/250)))
    ax.xaxis.set_minor_locator(FixedLocator(ticks[::minor_stride]))


def marker_limits(ax, xs, marker_size, temporal=False):
    """Use only enough end padding for the marker radius (in points)."""
    xs=mdates.date2num(xs) if temporal else np.asarray(xs,dtype=float)
    if len(xs)<2 or xs[0]==xs[-1]: return
    width=ax.figure.get_figwidth()*ax.get_position().width*72
    fraction=min(.1,(marker_size/2+2)/width)
    pad=(xs[-1]-xs[0])*fraction/(1-2*fraction)
    ax.set_xlim(xs[0]-pad,xs[-1]+pad)
