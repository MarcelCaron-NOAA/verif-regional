"""EVS graphical conventions, independent of scientific processing."""
import os
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.offsetbox import OffsetImage, AnnotationBbox
from ..configuration import merge

# Defaults ported from EVS ush/cam/plotter.py. Specialized diagrams use their
# own figure geometry, but share fonts and legend settings.
RC = {'axes.formatter.useoffset':False,'axes.labelpad':10,'axes.labelsize':14,
      'axes.labelweight':'bold','axes.titlecolor':'black','axes.titlelocation':'center',
      'axes.titlepad':10,'axes.titlesize':15,'axes.titleweight':'bold',
      'figure.figsize':(16,8),'figure.subplot.bottom':.27,'figure.subplot.left':.1,
      'figure.subplot.right':.95,'figure.subplot.top':.87,'font.size':16,'font.weight':'bold',
      'legend.handletextpad':.4,'legend.handlelength':3.,'legend.borderaxespad':.5,
      'legend.columnspacing':3.,'legend.frameon':True,'legend.fontsize':12,
      'legend.loc':'upper center','lines.linewidth':1.,'xtick.labelsize':16,
      'xtick.major.pad':10,'ytick.labelsize':16,'ytick.major.pad':10}


def rc_settings(appearance, plot_type):
    rc = RC.copy()
    if plot_type=='vertprof':
        rc.update({'figure.figsize':(16,16),'axes.titlesize':17,'legend.fontsize':17,
                   'figure.subplot.top':.93,'figure.subplot.bottom':.15})
    if plot_type in ('perfdiag','roc'):
        rc.update({'figure.figsize':(10,8.37),'legend.fontsize':10,'figure.subplot.right':.77,
                   'figure.subplot.left':.23,'figure.subplot.top':.876,'figure.subplot.bottom':.264})
    rc.update(appearance.get('rc',{}))
    return rc


def model_styles(cfg):
    styles = cfg['styles']
    def resolve(name, trail=()):
        if name in trail: raise ValueError(f'Cyclic style inheritance: {trail+(name,)}')
        value = styles[name].copy()
        parent = value.pop('base',value.pop('extends',None))
        return merge(resolve(parent,trail+(name,)),value) if parent else value
    result = {}
    used = set()
    # Reserve named styles before assigning generic styles.
    for ident,d in cfg['datasets'].items():
        if isinstance(d['style'],str) and d['style'] in styles:
            style = resolve(d['style']); result[ident] = style
            used.add(style['color'])
    for ident,d in cfg['datasets'].items():
        if ident in result: continue
        if isinstance(d['style'],dict):
            base = d['style'].get('base',d['style'].get('extends'))
            if base is None:
                base = ident if ident in styles else next((k for k in styles if k.startswith('model') and styles[k]['color'] not in used),None)
            if not base: raise ValueError('Generic style palette exhausted; specify style.base or define another style')
            if base not in styles: raise ValueError(f'{ident}: unknown style.base {base}')
            style = merge(resolve(base),{k:v for k,v in d['style'].items() if k not in ('base','extends')})
        else:
            name = next((k for k in styles if k.startswith('model') and styles[k]['color'] not in used),None)
            if name is None: raise ValueError('Generic style palette exhausted; define another style')
            style = resolve(name)
        result[ident] = style; used.add(style['color'])
    return result


def decorate(fig, ax, cfg, spec):
    appearance = spec['appearance']
    if appearance.get('grid',True):
        ax.grid(visible=True,which='major',axis='both',alpha=.5,linestyle='--',linewidth=.5,zorder=0)
        if spec['type'] not in ('perfdiag','roc'):
            ax.grid(visible=True,which='minor',axis='both',alpha=.35,linestyle='--',linewidth=.5,zorder=0)
    # Diagrams need the grid above the filled CSI contours (zorder=1)
    # but below the forecast curves and markers.
    ax.set_axisbelow('line' if spec['type']=='perfdiag' else True)
    if appearance.get('show_logos',True):
        root = os.environ.get('VR_FIX_ROOT') or os.environ.get('FIXevs')
        if root:
            for side,filename in [('left','noaa.png'),('right','nws.png')]:
                path = Path(root)/'logos'/filename
                if path.is_file():
                    diagram=spec['type'] in ('perfdiag','roc')
                    box = OffsetImage(plt.imread(path),zoom=.4 if diagram else .65)
                    x=(.15 if side=='left' else .85) if diagram else (ax.get_position().x0 if side=='left' else ax.get_position().x1)
                    artist=AnnotationBbox(box,(x,.995),xycoords=fig.transFigure,
                                    box_alignment=(0 if side=='left' else 1,1),frameon=False,pad=0)
                    artist.set_gid('plot-logo-'+side)
                    ax.add_artist(artist)


def legend(ax, n, **kwargs):
    defaults = dict(framealpha=1,bbox_to_anchor=(.5,-.15),ncol=min(4,n),frameon=True,numpoints=2,
                    borderpad=.8,labelspacing=1.)
    defaults.update(kwargs)
    ax.legend(**defaults)
