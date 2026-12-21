"""Render statistical line figures; no STAT parsing or metric calculations."""
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import NullFormatter
from ..formatting.axes import metric_axis, discrete_axis, time_axis, marker_limits
from ..formatting.labels import metric_values, threshold_labels, conversion, dependent_label, nonnegative_field_metric
from ..formatting.style import legend
from ..configuration import integer_choices
from ush.configuration import forecast_leads, time_pairs
from ..selection import time_slots


def render(data, cfg, spec, meta, styles):
    fig,ax=plt.subplots()
    t=spec['type']; metric=spec['metrics'][0]; app=spec['appearance']
    vertical=t=='vertprof'; temporal=t=='timeseries'
    data=data.copy()
    if temporal: data['X']=pd.to_datetime(data.X)
    else: data['X']=pd.to_numeric(data.X)
    dates=spec.get('dates',cfg['dates'])
    xs=sorted(pd.Timestamp(x) for x in data.X.unique()) if temporal else sorted(data.X.unique())
    if app.get('missing_x','gap')=='gap':
        if t=='fhrmean' and spec.get('forecast_hours') is not None: xs=sorted(set(xs)|{lead for _,_,lead in time_pairs(spec)})
        if t=='vhrmean' and spec.get(spec.get('hour_axis','valid')+'_hours') is not None: xs=sorted(set(xs)|set(integer_choices(spec[spec.get('hour_axis','valid')+'_hours'])))
        if t=='nbrscale' and spec.get('neighborhood_widths') is not None: xs=sorted(set(xs)|set(integer_choices(spec['neighborhood_widths'])))
        if temporal:
            # Missing requested slots become gaps, not interpolated scores.
            xs=sorted(set(xs)|set(time_slots(dates,spec,meta.get('actual_'+dates['by']+'_hours',[]))))
    # Keep native X keys for reindexing and counts, but put threshold curves
    # on a real, evenly scaled display-unit axis.
    a,b,_=conversion(meta,app)
    display_xs=[x*a+b for x in xs] if t=='threshmean' and meta.get('FCST_VAR')!='PTYPE' else xs
    x_display=dict(zip(xs,display_xs))
    all_values=[]; unit=''
    model_handles=[]; metric_handles=[]
    metrics=spec['metrics']
    paired=len(metrics)>1
    # A single observation reference is valid only if all curves genuinely
    # share it. Otherwise show each dataset's own observation series.
    ref_metric=metrics[1] if paired else None
    shared_reference=False
    if ref_metric in ('OBAR','ORATE','OBAR_SPEED','OBAR_DIR'):
        ref=data[data.METRIC==ref_metric].pivot(index='X',columns='DATASET_ID',values='VALUE').reindex(xs)
        shared_reference=(ref.shape[1]==len(cfg['datasets']) and
                          all(np.array_equal(ref.iloc[:,0],ref[col],equal_nan=True) for col in ref.columns[1:]))
        if shared_reference and spec['processing'].get('confidence_intervals',{}).get('enabled'):
            for bound in ('CI_LOWER','CI_UPPER'):
                ci=data[data.METRIC==ref_metric].pivot(index='X',columns='DATASET_ID',values=bound).reindex(xs)
                shared_reference &= all(np.array_equal(ci.iloc[:,0],ci[col],equal_nan=True) for col in ci.columns[1:])
    if paired:
        # A compact independent key for metric line style and model color.
        for j,m in enumerate(metrics):
            metric_handles.append(Line2D([],[],color=cfg['styles']['obs']['color'] if j==1 and shared_reference else 'black',linestyle='--' if j==1 else '-',linewidth=4,label=m))
        if ref_metric in ('OBAR','ORATE','OBAR_SPEED','OBAR_DIR') and not shared_reference:
            print(f'  {ref_metric}: observation values differ across models; retaining individual dashed curves',flush=True)
            # Diagnostic only: do not average unequal observation populations.
            reference=ref.columns[0]
            for ident in ref.columns[1:]:
                delta=(ref[ident]-ref[reference]).abs().dropna()
                different=delta[delta>1e-10]
                if not different.empty:
                    x=different.idxmax()
                    counts=data[(data.X==x)&(data.METRIC==ref_metric)].set_index('DATASET_ID')
                    detail=''
                    if 'MATCHED_PAIRS' in counts:
                        detail=f'; matched pairs {reference}={counts.loc[reference,"MATCHED_PAIRS"]}, {ident}={counts.loc[ident,"MATCHED_PAIRS"]}'
                    print(f'    {ident} vs {reference}: {len(different)}/{len(delta)} shared coordinates differ; max difference {different.max():.6g} at {x}: {reference}={ref.loc[x,reference]:.6g}, {ident}={ref.loc[x,ident]:.6g}{detail}',flush=True)
    for i,(ident,d) in enumerate(cfg['datasets'].items()):
        if paired:
            proxy=dict(styles[ident],linestyle='solid')
            proxy.setdefault('markeredgecolor','white'); proxy.setdefault('markeredgewidth',2.)
            model_handles.append(Line2D([],[],label=d['label'],**proxy))
        for j,m in enumerate(metrics):
            if j==1 and shared_reference and i>0: continue
            g=data[(data.DATASET_ID==ident)&(data.METRIC==m)].set_index('X').reindex(xs)
            values,unit=metric_values(m,g.VALUE.to_numpy(float),meta,app)
            all_values.extend(values)
            style=dict(cfg['styles']['obs'] if j==1 and shared_reference else styles[ident])
            style.setdefault('markeredgecolor','white'); style.setdefault('markeredgewidth',2.)
            if paired: style['linestyle']='--' if j==1 else 'solid'
            ax.plot(values if vertical else display_xs,xs if vertical else values,label='_nolegend_' if paired else d['label'],**style)
            if 'CI_LOWER' in g and spec['processing'].get('confidence_intervals',{}).get('enabled'):
                lo,_=metric_values(m,g.CI_LOWER.to_numpy(float),meta,app)
                hi,_=metric_values(m,g.CI_UPPER.to_numpy(float),meta,app)
                all_values.extend(lo); all_values.extend(hi)
                # Draw the actual interval endpoints, even for an asymmetric
                # bootstrap interval that does not contain the point estimate.
                mid=(lo+hi)/2; err=(hi-lo)/2
                ok=np.isfinite(mid)&np.isfinite(err)
                if ok.any():
                    coord=np.asarray(xs if vertical else display_xs)[ok]
                    ax.errorbar(mid[ok] if vertical else coord,coord if vertical else mid[ok],
                                xerr=err[ok] if vertical else None,yerr=None if vertical else err[ok],
                                fmt='none',ecolor=style['color'],elinewidth=style['linewidth'],
                                capsize=10.,capthick=style['linewidth'],alpha=.70,zorder=0)
    axis_metric='ME' if 'ME' in metrics else metric
    metric_label=dependent_label(cfg,spec,meta)
    nonnegative=nonnegative_field_metric(spec,meta)
    if vertical:
        ax.set_ylabel('Pressure Level (hPa)'); ax.set_xlabel(metric_label); ax.set_yscale('log'); ax.set_ylim(max(xs)*1.03,min(xs)/1.03)
        discrete_axis(ax,xs,orientation='y',fit_labels=True); ax.yaxis.set_minor_formatter(NullFormatter())
        metric_axis(ax,axis_metric,all_values,app,'x',nonnegative=nonnegative)
    else:
        xlabel={'fhrmean':'Forecast Lead Hour','vhrmean':f'{spec.get("hour_axis","valid").capitalize()} Hour (UTC)','timeseries':'Initialization Date' if dates['by']=='init' else 'Valid Date',
                'threshmean':'Forecast Threshold','nbrscale':'Neighborhood Width (Grid Points)'}[t]
        if t=='threshmean':
            _,_,unit_x=conversion(meta,app); xlabel+=f' ({unit_x})' if unit_x else ''
            discrete_axis(ax,display_xs,threshold_labels(xs,meta,app),numeric_minor=meta.get('FCST_VAR')!='PTYPE')
        elif temporal:
            time_axis(ax,xs)
        elif t=='nbrscale':
            labels=None
            if meta.get('grid_spacing_km'):
                xlabel='Neighborhood Width (km; nominal)'
                labels=[f'{x*meta["grid_spacing_km"]:g}' for x in xs]
            discrete_axis(ax,xs,labels,fit_labels=True)
        else: discrete_axis(ax,xs)
        ax.set_xlabel(xlabel); ax.set_ylabel(metric_label); metric_axis(ax,axis_metric,all_values,app,nonnegative=nonnegative)
        marker_limits(ax,display_xs,max(float(s.get('markersize',0)) for s in styles.values()),temporal=temporal)
    if app.get('show_sample_sizes',True) and spec['processing']['equalization']['enabled']:
        col='EVENT_COUNT' if t=='threshmean' and data.EVENT_COUNT.notna().any() else 'FORECAST_COUNT'
        counts=data[data.METRIC==metric].pivot(index='X',columns='DATASET_ID',values=col)
        counts=counts.reindex(index=xs,columns=list(cfg['datasets']))
        # Counts remain case-level, not matched-pair counts. Use a range
        # rather than average if the observation populations differ.
        annotations=[]
        for x,row in counts.iterrows():
            # A lead may have fewer participating models (e.g. F084
            # is RRFS-only). Count only the aggregates that exist at X;
            # an entirely missing coordinate still has no annotation.
            participating = row.dropna()
            if participating.empty: continue
            lo,hi=int(participating.min()),int(participating.max())
            annotations.append((x,str(lo) if lo==hi else f'{lo}–{hi}'))
        if annotations:
            width=(fig.get_figheight()*ax.get_position().height if vertical else fig.get_figwidth()*ax.get_position().width)*72
            max_len=max(len(label) for _,label in annotations)
            stride=max(1,int(np.ceil(len(xs)*max(10, max_len*7+2)/width)))
            index={x:i for i,x in enumerate(xs)}
            major_pressure=set(ax.get_yticks()) if vertical else set()
            for x,label in annotations:
                if (x in major_pressure if vertical else index[x]%stride==0):
                    if vertical:
                        ax.annotate(label,xy=(1,x),xycoords=('axes fraction','data'),xytext=(6,0),textcoords='offset points',va='center',fontsize=11,color='dimgrey',ha='left')
                    else:
                        ax.annotate(label,xy=(x_display[x],1),xycoords=('data','axes fraction'),xytext=(0,12),textcoords='offset points',va='top',fontsize=11,color='dimgrey',ha='center')
            if vertical:
                ax.annotate('#SAMPLES',xy=(1,1),xycoords='axes fraction',xytext=(9,5),textcoords='offset points',va='bottom',fontsize=11,color='dimgrey',ha='right')
            else:
                ax.annotate('#EVENTS' if col=='EVENT_COUNT' else '#SAMPLES',xy=(0,1),xycoords='axes fraction',xytext=(-16,21),textcoords='offset points',va='top',fontsize=11,color='dimgrey',ha='right')
            if any('–' in label for _,label in annotations):
                print('  Sample annotations: contributing case counts differ by model; showing ranges',flush=True)
    if axis_metric in ('ME','FBIAS'):
        (ax.axvline if vertical else ax.axhline)(0 if axis_metric=='ME' else 1,color='black',linestyle='--',linewidth=1,zorder=0)
    ax.tick_params(which='major',length=8)
    ax.tick_params(which='minor',length=4,labelbottom=False,labelleft=False)
    # A small reduction in label padding separates the label from the
    # legend without changing the shared horizontal subplot geometry.
    if 'axes.labelpad' not in app.get('rc',{}):
        ax.xaxis.labelpad=max(0,ax.xaxis.labelpad-4)
    legend_args={'bbox_to_anchor':(.5,-.06),'labelspacing':.55,
                 'borderpad':.55,'columnspacing':1.6,'handlelength':2.6} if vertical else {}
    if paired:
        handles=metric_handles+model_handles
        legend(ax,len(handles),handles=handles,**legend_args)
    else:
        legend(ax,len(ax.get_legend_handles_labels()[0]),**legend_args)
    return fig,ax
