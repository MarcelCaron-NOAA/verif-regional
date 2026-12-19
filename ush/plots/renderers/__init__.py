"""Dispatch independent of the aggregation implementation."""
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from .line import render as line
from .diagrams import performance, roc
from ..formatting.style import rc_settings, model_styles, decorate
from ..formatting.labels import title, model_label


def render(data,cfg,spec,meta,target):
    from ..configuration import plot_models
    # Assign colors from the complete request so the same model keeps its style
    # across plots with different subsets.
    styles = model_styles(cfg)
    cfg = dict(cfg, datasets={key:dict(cfg['datasets'][key], label=model_label(cfg['datasets'][key],cfg,spec,meta))
                              for key in plot_models(cfg,spec)})
    with plt.rc_context(rc_settings(spec['appearance'],spec['type'])):
        fn={'perfdiag':performance,'roc':roc}.get(spec['type'],line)
        fig,ax=fn(data,cfg,spec,meta,styles)
        try:
            decorate(fig,ax,cfg,spec)
            diagram=spec['type'] in ('perfdiag','roc')
            heading=ax.set_title(title(cfg,spec,meta),pad=10 if diagram else 23 if spec['appearance'].get('show_sample_sizes') else 10)
            # Fit the actual text, rather than rely on a fixed character limit.
            # Retain the three-line layout and reserve space for corner logos.
            fig.canvas.draw()
            renderer=fig.canvas.get_renderer()
            extent=heading.get_window_extent(renderer)
            center=(extent.x0+extent.x1)/2
            # Reserve the logo area when the title shares that vertical band.
            # Keep existing diagram geometry, but prevent clipping/overlap on
            # the shared line renderer (including long combined-metric titles).
            left,right=5.,fig.bbox.width-5.
            if not diagram:
                for artist in ax.artists:
                    if artist.get_gid() not in ('plot-logo-left','plot-logo-right'): continue
                    box=artist.get_window_extent(renderer)
                    if box.y1>=extent.y0 and box.y0<=extent.y1:
                        if artist.get_gid()=='plot-logo-left': left=max(left,box.x1+5)
                        else: right=min(right,box.x0-5)
            width=2*min(center-left,right-center)
            if 0<width<extent.width:
                heading.set_fontsize(heading.get_fontsize()*width/extent.width)
            leg=ax.get_legend()
            if leg is not None:
                if spec['type']=='vertprof':
                    # Preserve the intended font size by allocating space below
                    # the pressure axis. Moving the subplot also moves its label
                    # and anchored legend together; no clipping at the canvas.
                    for _ in range(4):
                        fig.canvas.draw()
                        bounds=leg.get_window_extent(fig.canvas.get_renderer())
                        if bounds.y0>=8: break
                        bottom=fig.subplotpars.bottom+(8-bounds.y0)/fig.bbox.height
                        if bottom>=.38: break
                        fig.subplots_adjust(bottom=bottom)
                # Shrink as a last resort for unusually long legend labels.
                for _ in range(8):
                    fig.canvas.draw()
                    bounds=leg.get_window_extent(fig.canvas.get_renderer())
                    if bounds.x0>=4 and bounds.x1<=fig.bbox.width-4 and bounds.y0>=4: break
                    for text in leg.get_texts(): text.set_fontsize(text.get_fontsize()*.92)
            fig.savefig(target,dpi=int(spec['appearance']['dpi']))
        finally:
            plt.close(fig)
