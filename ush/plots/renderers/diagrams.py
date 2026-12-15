"""Performance and ROC diagrams from plot-ready coordinates."""
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.colors import ListedColormap
from ..formatting.labels import threshold_labels, conversion
from ..formatting.style import legend

MARKERS=['o','P','^','X','s','D','v','p','<','d',r'$\spadesuit$','>',r'$\clubsuit$']
MARKER_SIZES=[10,11,11,11,10,11,10,11,11,11,11,11,11]
BIAS_LEVELS=(.1,.2,.4,.6,.8,1.,1.2,1.5,2.,3.,5.,10.)


def bias_label_position(bias, radius=.75):
    # EVS performance_diagram.py: intersect each POD=bias*SR
    # contour with a common circle centered on the origin.
    x=radius/np.hypot(1.,bias)
    return x,bias*x


def performance(data,cfg,spec,meta,styles):
    fig,ax=plt.subplots()
    x,y=np.meshgrid(np.linspace(.001,1,201),np.linspace(.001,1,201))
    csi=1/(1/x+1/y-1); bias=y/x
    colors=ListedColormap(['#ffffff','#f5f5f5','#ececec','#dfdfdf','#cbcbcb','#b2b2b2','#8e8e8e','#6f6f6f','#545454','#3f3f3f'])
    lines=ax.contour(x,y,bias,levels=BIAS_LEVELS,colors='gray',linestyles='--')
    contour=ax.contourf(x,y,csi,levels=np.linspace(0,1,11),cmap=colors)
    ax.clabel(lines,fmt='%.1f',fontsize=10,manual=[bias_label_position(b) for b in BIAS_LEVELS])
    cax=fig.add_axes([.775,.264,.01,.612]); cb=fig.colorbar(contour,cax=cax,ticks=np.linspace(0,1,11),drawedges=True)
    cb.dividers.set_color('black'); cb.dividers.set_linewidth(2); cb.ax.tick_params(labelsize=12,right=False)
    cb.set_label('Critical Success Index')
    thresholds=sorted(data.X.unique())
    if len(thresholds)>len(MARKERS): raise ValueError('Too many performance diagram thresholds; select at most 13')
    marker_map=dict(zip(thresholds,MARKERS))
    sizes=dict(zip(thresholds,MARKER_SIZES))
    labels=threshold_labels(thresholds,meta,spec['appearance'])
    if meta.get('source_line_type') != 'MCTC':
        _,_,unit=conversion(meta,spec['appearance'])
        if unit: labels=[f'{label} {unit}' for label in labels]
    if spec['appearance'].get('show_sample_sizes',True) and spec['processing']['equalization']['enabled'] and 'EVENT_COUNT' in data:
        # Case-level equalization does not guarantee identical observed event
        # counts across model-specific matched populations. Never average counts.
        counts=data[data.METRIC=='SR'].pivot(index='X',columns='DATASET_ID',values='EVENT_COUNT')
        for i,t in enumerate(thresholds):
            row=counts.loc[t].reindex(list(cfg['datasets'])) if t in counts.index else None
            if row is None or row.isna().any(): continue
            lo,hi=int(row.min()),int(row.max())
            labels[i]+=f' ({lo})' if lo==hi else f' ({lo}–{hi})'
            if lo!=hi: print(f'  {labels[i]}: observed-event forecast counts differ by model; showing range',flush=True)
    handles=[Line2D([],[],color='black',marker=marker_map[t],markerfacecolor='white',markeredgecolor='black',markeredgewidth=2.,linestyle='None',markersize=sizes[t],label=label) for t,label in zip(thresholds,labels)]
    for ident,d in cfg['datasets'].items():
        g=data[data.DATASET_ID==ident].pivot(index='X',columns='METRIC',values='VALUE').reindex(thresholds)
        s=styles[ident]
        # Nominal precipitation categories have no continuous ordering.
        if meta.get('source_line_type') != 'MCTC':
            ax.plot(g.SR,g.POD,color=s['color'],linestyle=s['linestyle'],linewidth=s['linewidth'])
        for t,row in g.iterrows():
            ax.scatter(row.SR,row.POD,color=s['color'],marker=marker_map[t],s=sizes[t]**2,edgecolors='white',linewidths=1.5,zorder=10)
        handles.append(Line2D([],[],color=s['color'],linestyle=s['linestyle'],linewidth=s['linewidth']*2,label=d['label']))
    legend(ax,len(handles),handles=handles,ncol=min(5,len(handles)),numpoints=1)
    ax.set(xlabel='Success Ratio (1-FAR)',ylabel='Probability of Detection',xlim=(0,1),ylim=(0,1),xticks=np.linspace(0,1,11),yticks=np.linspace(0,1,11))
    # Match EVS subplot geometry: .54 figure width by .612 figure height.
    # Equal aspect shrinks the axes horizontally and opens a colorbar gap.
    ax.set_aspect('auto')
    return fig,ax


def roc(data,cfg,spec,meta,styles):
    fig,ax=plt.subplots()
    handles=[]
    for ident,d in cfg['datasets'].items():
        g=data[data.DATASET_ID==ident].sort_values('X',ascending=False)
        style=dict(styles[ident])
        style['markersize']=min(9.,float(style.get('markersize',9.)))
        style['markeredgecolor']='white'
        style['markeredgewidth']=1.5
        # Keep threshold markers above the reference line, as in perfdiag.
        ax.plot(g.POFD,g.POD,**dict(style,marker='None',zorder=2))
        ax.plot(g.POFD,g.POD,**dict(style,linestyle='None',zorder=4))
        handles.append(Line2D([],[],label=d['label'],**style))
    # Above the colored curves but below markers so it remains apparent
    # even if one model lies exactly on the no-discrimination diagonal.
    ax.plot([0,1],[0,1],color='dimgray',linestyle='--',linewidth=1.,zorder=3)
    ax.set(xlabel='Probability of False Detection',ylabel='Probability of Detection',xlim=(0,1),ylim=(0,1),xticks=np.linspace(0,1,11),yticks=np.linspace(0,1,11))
    ax.set_aspect('equal'); legend(ax,len(handles),handles=handles)
    return fig,ax
