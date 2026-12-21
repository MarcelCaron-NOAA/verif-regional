"""Compact synthetic end-to-end tests; no WCOSS2 or EVS runtime required."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
import yaml
import numpy as np
import pandas as pd
from ush.plots.configuration import resolve
from ush.plots.ingestion import read_stat, schema_directory
from ush.plots.metrics import native
from ush.plots.aggregation import reduce_rows
from scripts.plots.run import run, render_cached

HEADER='VERSION MODEL DESC FCST_LEAD FCST_VALID_BEG FCST_VALID_END OBS_LEAD OBS_VALID_BEG OBS_VALID_END FCST_VAR FCST_UNITS FCST_LEV OBS_VAR OBS_UNITS OBS_LEV OBTYPE VX_MASK INTERP_MTHD INTERP_PNTS FCST_THRESH OBS_THRESH COV_THRESH ALPHA LINE_TYPE'
LAYOUTS={'SL1L2':'TOTAL FBAR OBAR FOBAR FFBAR OOBAR MAE','CTC':'TOTAL FY_OY FY_ON FN_OY FN_ON EC_VALUE',
         'NBRCNT':'TOTAL FBS FBS_BCL FBS_BCU FSS FSS_BCL FSS_BCU AFSS AFSS_BCL AFSS_BCU UFSS UFSS_BCL UFSS_BCU F_RATE F_RATE_BCL F_RATE_BCU O_RATE O_RATE_BCL O_RATE_BCU',
         'PCT':'TOTAL (N_THRESH) THRESH_[0-9]* OY_[0-9]* ON_[0-9]*',
         'PSTD':'TOTAL (N_THRESH) BASER BASER_NCL BASER_NCU RELIABILITY RESOLUTION UNCERTAINTY ROC_AUC BRIER BRIER_NCL BRIER_NCU BRIERCL BRIERCL_NCL BRIERCL_NCU BSS BSS_SMPL THRESH_[0-9]*'}


def fixture(root):
    tables=root/'tables'; tables.mkdir()
    (tables/'met_header_columns_V12.0.txt').write_text('\n'.join(f'V12.0 : STAT : {k} : {HEADER} {v}' for k,v in LAYOUTS.items()))
    paths={}
    for ident,error in [('control',2),('experiment',3)]:
        files=root/ident; files.mkdir(); paths[ident]=str(files/'*.stat')
        data=[]
        def row(kind,day,lead,var,level,obs,unit,obtype,points,threshold,values,obs_level=None):
            valid=dt.datetime(2026,11,day,12)+dt.timedelta(hours=lead-24)
            stamp=valid.strftime('%Y%m%d_%H%M%S')
            prefix=f'V12.0.1 hrrr test {lead:02d}0000 {stamp} {stamp} 000000 {stamp} {stamp} {var} {unit} {level} {obs} {unit} {obs_level or level} {obtype} CONUS BILIN {points} {threshold} {threshold} NA 0.05 {kind}'
            data.append(prefix+' '+' '.join(map(str,values)))
        for day in (23,24):
            for lead in (12,24):
                for level in ('Z2','P850','P500'):
                    f=280+error+(lead-12)/12; o=280
                    row('SL1L2',day,lead,'TMP',level,'TMP','K','OBS',4,'NA',[100,f,o,f*o,f*f,o*o,abs(f-o)])
            for threshold in ('>=2.54','>=25.4'):
                # 100 points; nonidentical rates but common cases.
                row('CTC',day,24,'APCP','A24','APCP','kg/m^2','CCPA',1,threshold,[100,20-error,5+error,10,65,0])
                for width in (1,3,5):
                    row('NBRCNT',day,24,'APCP','A24','APCP','kg/m^2','CCPA',width**2,threshold,[100,.1,'NA','NA',.2+width*.1-error*.02,'NA','NA',.8,'NA','NA',.5,'NA','NA',.2,'NA','NA',.25,'NA','NA'])
            row('PCT',day,24,'Prob_MXUPHL25_A24_geHWT','A24','Fscale_mask','decimal','LSR',1,'NA',[100,3,0,10,70,.5,10,10,1],obs_level='*,*')
            row('PSTD',day,24,'Prob_MXUPHL25_A24_geHWT','A24','Fscale_mask','decimal','LSR',1,'NA',[100,3,.2,'NA','NA',.05,.04,.16,.7,.15,'NA','NA',.16,'NA','NA',.1,.1,0,.5,1],obs_level='*,*')
        # Explicit files source deliberately contains several families; filter by variable.
        (files/'test.stat').write_text('VERSION\n'+'\n'.join(data)+'\n')
    cfg={'name':'test','dataset_defaults':{'source':'stat_files','model':'hrrr'},
         'datasets':{key:{'files':[path]} for key,path in paths.items()},'dates':{'start':'20261123','end':'20261124'},
         'selection':{'regions':['CONUS']},'runtime':{'schema_dir':str(tables)},'output':{'root':str(root/'output')},
         'appearance':{'show_logos':False},'plots':[
         dict(type=t,family='grid2obs',observation='metar',variables=['TMP2m'],metrics=['RMSE'],forecast_hours=[12,24]) for t in ('fhrmean','vhrmean','timeseries')]+[
         dict(type='vertprof',family='grid2obs',observation='raob',variables=['TMP'],metrics=['RMSE'],forecast_hours=[24]),
         dict(type='threshmean',family='precip',observation='ccpa',variables=['APCP_24'],metrics=['ETS'],forecast_hours=[24]),
         dict(type='perfdiag',family='precip',observation='ccpa',variables=['APCP_24'],forecast_hours=[24]),
         dict(type='nbrscale',family='precip',observation='ccpa',variables=['APCP_24'],metrics=['FSS'],thresholds=['>=25.4'],forecast_hours=[24]),
         dict(type='roc',family='severe',observation='lsr',variables=['Prob_MXUPHL25_A24_geHWT'],forecast_hours=[24]) ]}
    p=root/'request.yaml'; p.write_text(yaml.safe_dump(cfg,sort_keys=False)); return p


class PlotTests(unittest.TestCase):
    def test_pipeline_all_types(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); cfg=resolve(fixture(root)); run(cfg,'run')
            out=root/'output/test'; manifest=json.loads((out/'jobs/manifest.json').read_text())
            self.assertEqual(len(manifest['entries']),8)
            self.assertEqual(len(list((out/'plots').glob('*.png'))),8)
            fhr=next(e for e in manifest['entries'] if e['spec']['type']=='fhrmean')
            df=pd.read_csv(out/'plot_data'/f'{fhr["name"]}.csv')
            self.assertEqual(set(df.DATASET_ID),{'control','experiment'})
            self.assertEqual(df.query('DATASET_ID=="control" and X==12').VALUE.iloc[0],2.)
            self.assertTrue((df.FORECAST_COUNT==2).all())
            render_cached(out,root/'rerendered'); self.assertEqual(len(list((root/'rerendered').glob('*.png'))),8)

    def test_template_discovery(self):
        from ush.plots.ingestion import _template, discover
        day = dt.datetime(2026, 11, 23)
        self.assertEqual(
            _template('{MODEL_upper}/{model_lower}/{family}/{run_case}/{valid_date}/{valid?fmt=%Y%m%d}',
                      'HrRr', 'grid2obs', day),
            'HRRR/hrrr/grid2obs/grid2obs/20261123/20261123')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            request = fixture(root)
            cfg = yaml.safe_load(request.read_text())
            cfg['dataset_defaults'] = {'source': 'evs', 'root': str(root)}
            cfg['datasets'] = ['hrrr']
            request.write_text(yaml.safe_dump(cfg))
            cfg = resolve(request)
            for family in ('grid2obs', 'precip', 'snowfall', 'radar', 'severe'):
                p = root / 'hrrr.20261123' / f'evs.stats.hrrr.atmos.{family}.v20261123.stat'
                p.parent.mkdir(exist_ok=True)
                p.write_text('test record\n')
                self.assertEqual(discover(cfg, 'hrrr', family), [p.resolve()])

    def test_init_date_file_search(self):
        from ush.plots.ingestion import discover
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            request=fixture(root)
            cfg=yaml.safe_load(request.read_text())
            cfg['dataset_defaults']={'source':'evs','root':str(root)}
            cfg['datasets']=['hrrr']
            cfg['dates']={'by':'init','start':'20261123','end':'20261123'}
            cfg['selection']={'init_hours':[12], 'forecast_hours':{'start':3,'end':36,'step':3}}
            cfg['plots']=[dict(type='perfdiag',family='grid2obs',variables=['PTYPE'])]
            request.write_text(yaml.safe_dump(cfg))
            cfg=resolve(request)
            paths=[]
            for day in range(22,29):
                date=f'202611{day}'
                p=root/f'hrrr.{date}'/f'evs.stats.hrrr.atmos.grid2obs.v{date}.stat'
                p.parent.mkdir(); p.write_text('test record\n'); paths.append(p.resolve())
            self.assertEqual(discover(cfg,'hrrr','grid2obs'), paths[1:4])
            cfg['plots'][0]['forecast_hours']=[6]
            self.assertEqual(discover(cfg,'hrrr','grid2obs'), paths[1:2])
            cfg['plots'].append(dict(type='perfdiag',family='grid2obs',variables=['PTYPE'],forecast_hours=[60]))
            self.assertEqual(discover(cfg,'hrrr','grid2obs'), paths[1:5])
            cfg['plots']=[dict(type='perfdiag',family='grid2obs',variables=['PTYPE'])]
            del cfg['selection']['forecast_hours']
            self.assertEqual(discover(cfg,'hrrr','grid2obs'), paths)
            cfg['selection']['forecast_hours']=[24]
            cfg['datasets']['hrrr']['valid_search_days']=0
            self.assertEqual(discover(cfg,'hrrr','grid2obs'), paths[1:3])

    def test_ptype_metar_definition(self):
        from ush.plots.selection import filter_variable
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            frame=pd.DataFrame({'FCST_VAR':['PTYPE']*3,'OBS_VAR':['PRWE','PTYPE','OTHER'],
                                'FCST_LEV':['Z0']*3,'OBS_LEV':['Z0']*3})
            result=filter_variable(frame,cfg,dict(family='grid2obs',observation='metar'),'PTYPE','MCTC')
            self.assertEqual(list(result.OBS_VAR),['PRWE','PTYPE'])

    def test_observation_only_threshold_labels_and_selection(self):
        from ush.plots.formatting.labels import title
        from ush.plots.formatting.filenames import plot_filename
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); request=fixture(root)
            for ident in ('control','experiment'):
                path=root/ident/'test.stat'
                data=[]
                for line in path.read_text().splitlines():
                    fields=line.split()
                    if len(fields)>24 and fields[9:12]==['TMP','K','Z2']:
                        fields[9]=fields[12]='DPT'
                        for threshold in ('NA','>=283.15','>=288.706'):
                            fields[19:21]=['NA',threshold]
                            data.append(' '.join(fields))
                path.write_text('VERSION\n'+'\n'.join(data)+'\n')
            raw=yaml.safe_load(request.read_text())
            raw['plots']=[dict(type='fhrmean',family='grid2obs',observation='metar',
                              variables=['DPT2m'],metrics=['ME'],forecast_hours=[12,24])]
            request.write_text(yaml.safe_dump(raw))
            cfg=resolve(request); run(cfg,'aggregate')
            entries=json.loads((root/'output/test/jobs/manifest.json').read_text())['entries']
            self.assertEqual(len(entries),3)
            for entry in entries:
                threshold=entry['meta']['OBS_THRESH']
                text=title(cfg,entry['spec'],entry['meta'])
                if threshold=='NA':
                    self.assertNotIn('Obs >=',text)
                    self.assertNotIn('.obs_',entry['name'])
                else:
                    expected={'>=283.15':50,'>=288.706':60}[threshold]
                    self.assertIn(f'Obs >={expected} F',text)
                    self.assertIn(f'.obs_ge{expected}.',entry['name'])
            raw['name']='unconditioned'
            raw['plots'][0]['obs_thresholds']=['NA']
            request.write_text(yaml.safe_dump(raw))
            run(resolve(request),'aggregate')
            entries=json.loads((root/'output/unconditioned/jobs/manifest.json').read_text())['entries']
            self.assertEqual(len(entries),1)
            self.assertEqual(entries[0]['meta']['OBS_THRESH'],'NA')

    def test_evs_titles_and_filenames(self):
        from ush.plots.formatting.labels import title
        from ush.plots.formatting.filenames import plot_filename, numbers
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            spec=dict(type='fhrmean',family='grid2obs',variable='TMP2m',
                      metrics=['RMSE'],observation='metar',appearance=cfg['appearance'])
            meta=dict(FCST_VAR='TMP',FCST_LEV='Z2',FCST_UNITS='K',VX_MASK='CONUS',
                      actual_dates=['2026-11-23 00:00:00','2026-11-24 12:00:00'],
                      actual_init_hours=[0],actual_valid_hours=[0,6,12,18],actual_leads=[6,12,18,24])
            lines=title(cfg,spec,meta).splitlines()
            self.assertEqual(lines[1],'2-m Temperature (F), CONUS, Validation: METAR')
            self.assertEqual(lines[2],'Valid 00Z, 06Z, 12Z and 18Z 23 Nov 2026 to 24 Nov 2026')
            used=set(); name=plot_filename(cfg,spec,meta,used)
            self.assertEqual(name,'verif_regional.grid2obs.rmse.tmp_z2_metar.valid00-18by06z_20261123-20261124.fhr06-24by06.fhrmean.buk_conus')
            other=plot_filename(cfg,spec,dict(meta,INTERP_PNTS=4),used)
            self.assertNotEqual(name,other)
            self.assertEqual(numbers([6,12,24]),'06_12_24')
            severe=dict(spec,type='roc',family='severe',variable='Prob_MXUPHL25_A24_geHWT',metrics=[],observation='lsr',verification_grid='G211')
            smeta=dict(meta,FCST_VAR=severe['variable'],FCST_LEV='A1',FCST_UNITS='decimal',actual_leads=[24])
            self.assertTrue(title(cfg,severe,smeta).startswith('ROC Curve\n24-h '))
            self.assertTrue(plot_filename(cfg,severe,smeta,set()).endswith('.roc.G211_buk_conus'))

    def test_aggregation(self):
        g=pd.DataFrame({'TOTAL':[100,1000],'FBAR':[3.,5.],'OBAR':[0.,0.],'FOBAR':[0.,0.], 'FFBAR':[9.,25.],'OOBAR':[0.,0.],'MAE':[3.,5.]})
        self.assertAlmostEqual(native(reduce_rows(g,'SL1L2','evs'),'SL1L2','RMSE'),np.sqrt(17))
        self.assertAlmostEqual(native(reduce_rows(g,'SL1L2','pooled'),'SL1L2','RMSE'),np.sqrt(25900/1100))

    def test_combined_curves_and_ci(self):
        from ush.plots.renderers.diagrams import BIAS_LEVELS, bias_label_position
        for bias in BIAS_LEVELS:
            x,y=bias_label_position(bias)
            self.assertAlmostEqual(np.hypot(x,y),.75)
            self.assertAlmostEqual(y/x,bias)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); request=fixture(root)
            cfg=resolve(request)
            cfg['plots']=[dict(type='fhrmean',family='grid2obs',observation='metar',variables=['TMP2m'],metrics=['FBAR_OBAR'],forecast_hours=[12,24])]
            cfg['processing']['confidence_intervals'].update(enabled=True,min_samples=2,repetitions=50)
            run(cfg,'run')
            out=root/'output/test'; manifest=json.loads((out/'jobs/manifest.json').read_text())
            self.assertEqual(len(manifest['entries']),1)
            df=pd.read_csv(out/'plot_data'/f'{manifest["entries"][0]["name"]}.csv')
            self.assertEqual(set(df.METRIC),{'FBAR','OBAR'})
            self.assertTrue(np.allclose(df.CI_LOWER,df.VALUE))
            self.assertTrue(np.allclose(df.CI_UPPER,df.VALUE))

    def test_ptype_category_counts(self):
        from ush.plots.ingestion import columns_for
        from ush.plots.selection import ptype_contingencies
        layout=['TOTAL','(N_CAT)','F[0-9]*_O[0-9]*','EC_VALUE']
        values=[25,5]+[1]*25+[0]
        cols=columns_for(layout,values,'MCTC')
        self.assertEqual(len(cols),len(values))
        row=dict(zip(cols,values),FCST_VAR='PTYPE',FCST_THRESH='>=1,>=2,>=3,>=4',OBS_THRESH='>=1,>=2,>=3,>=4')
        converted=ptype_contingencies(pd.DataFrame([row]))
        self.assertEqual(list(converted.FCST_THRESH),['==1','==2','==3','==4'])
        self.assertTrue((converted[['FY_OY','FY_ON','FN_OY','FN_ON']].to_numpy()==[1,4,4,16]).all())

    def test_stream_pruning_before_payload(self):
        from ush.plots.ingestion import load_family, inspect_family
        from ush.plots.selection import prepare
        from ush.plots.plot_specs import requests, prepare_figures
        from contextlib import redirect_stdout
        import io
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); cfg=resolve(fixture(root))
            cfg['plots']=[dict(type='fhrmean',family='grid2obs',observation='metar',variables=['TMP2m'],metrics=['RMSE'],forecast_hours=[12,24])]
            for ident in cfg['datasets']:
                file=root/ident/'test.stat'
                line=next(line for line in file.read_text().splitlines() if ' TMP K Z2 ' in line)
                # An unrelated field with a deliberately unreadable payload
                # must never reach numeric decoding.
                noisy=line.split()[:len(HEADER.split())]
                noisy[HEADER.split().index('FCST_VAR')]='UNREQUESTED'
                with file.open('a') as stream: stream.write((' '.join(noisy)+' BAD_PAYLOAD\n')*20000)
            raw,_=load_family(cfg,'grid2obs',root/'tables')
            self.assertEqual(len(raw),8)
            self.assertEqual(set(raw.FCST_LEV),{'Z2'})
            result,_=next(prepare_figures(prepare(raw),cfg,next(requests(cfg))))
            self.assertAlmostEqual(result.query('DATASET_ID=="control" and X==12').VALUE.iloc[0],2.)
            # Inspect reports metadata even if a threshold request would
            # otherwise exclude every row; no numeric decoding is necessary.
            cfg['plots'][0]['thresholds']=['>=999']
            log=io.StringIO()
            with redirect_stdout(log): inspect_family(cfg,'grid2obs',root/'tables')
            self.assertIn('TMP/TMP Z2/Z2',log.getvalue())
            self.assertIn('threshold filters ignored',log.getvalue())

    def test_models_alias_and_shift_labels(self):
        from ush.plots.formatting.labels import model_label
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); request=fixture(root)
            obj=yaml.safe_load(request.read_text())
            obj['models']=obj.pop('datasets')
            obj['models']['experiment']['init_shift_hours']=-3
            obj['dates']['by']='init'
            request.write_text(yaml.safe_dump(obj)); cfg=resolve(request)
            d=cfg['datasets']['experiment']
            self.assertEqual(model_label(d,cfg,{'init_hours':[0,12]},{}),'experiment (21Z & 09Z)')
            self.assertEqual(model_label(d,cfg,{'init_hours':[12]},{}),'experiment (09Z)')
            self.assertEqual(model_label(d,cfg,{'dates':{'by':'valid'}},{}),'experiment-3H')
            obj['models']['experiment']['label']='Custom label'
            request.write_text(yaml.safe_dump(obj)); cfg=resolve(request)
            self.assertEqual(model_label(cfg['datasets']['experiment'],cfg,{'init_hours':[12]},{}),'Custom label')
            obj['datasets']=['hrrr']; request.write_text(yaml.safe_dump(obj))
            with self.assertRaisesRegex(ValueError,'either models or datasets'): resolve(request)

    def test_inspect_machine_environment(self):
        import os
        from unittest.mock import patch
        from scripts.plots.run import inspect_with_environment
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); request=fixture(root); cfg=resolve(request)
            cfg['runtime'].pop('schema_dir')
            setup=root/'env.sh'; setup.write_text('export MET_TABLES='+str(root/'tables')+'\n')
            profile=root/'machine.yaml'; profile.write_text('environment:\n  setup_script: env.sh\n')
            cfg['machine']={'profile':str(profile)}
            # Child process loads the schema from the configured setup script.
            with patch.dict(os.environ,{'MET_TABLES':'','MET_TABLE_DIR':''}):
                inspect_with_environment(cfg,False)

    def test_time_lag_equalization(self):
        from ush.plots.ingestion import load_family
        from ush.plots.selection import prepare
        from ush.plots.plot_specs import requests, prepare_figures
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); request=fixture(root)
            raw_cfg=yaml.safe_load(request.read_text())
            raw_cfg['datasets']['experiment']['init_shift_hours']=-3
            raw_cfg['plots']=[dict(type='fhrmean',family='grid2obs',observation='metar',variables=['TMP2m'],metrics=['RMSE'],forecast_hours=[12,24],init_hours=[12])]
            request.write_text(yaml.safe_dump(raw_cfg)); cfg=resolve(request)
            file=root/'experiment'/'test.stat'
            rows=[]
            for line in file.read_text().splitlines():
                fields=line.split()
                if fields[0]!='VERSION': fields[3]=f'{int(fields[3][:-4])+3:02d}0000'
                rows.append(' '.join(fields))
            file.write_text('\n'.join(rows)+'\n')
            raw,_=load_family(cfg,'grid2obs',root/'tables')
            df=prepare(raw)
            exp=df[df.DATASET_ID=='experiment']
            self.assertTrue((exp.ACTUAL_INIT.dt.hour==9).all())
            self.assertTrue((exp.INIT.dt.hour==12).all())
            self.assertTrue((exp.ACTUAL_LEAD_HOURS-exp.LEAD_HOURS==3).all())
            result,_=next(prepare_figures(df,cfg,next(requests(cfg))))
            self.assertEqual(set(result.X),{12,24})
            self.assertEqual(set(result.DATASET_ID),{'control','experiment'})

    def test_ptype_pruned_pipeline(self):
        from ush.plots.ingestion import load_family
        from ush.plots.selection import prepare
        from ush.plots.plot_specs import requests, prepare_figures
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); cfg=resolve(fixture(root))
            table=root/'tables/met_header_columns_V12.0.txt'
            with table.open('a') as stream:
                stream.write(f'\nV12.0 : STAT : MCTC : {HEADER} TOTAL (N_CAT) F[0-9]*_O[0-9]* EC_VALUE\n')
            cfg['plots']=[dict(type='perfdiag',family='grid2obs',observation='metar',variables=['PTYPE'],forecast_hours=[12],interp_methods=['BILIN'])]
            for ident in cfg['datasets']:
                file=root/ident/'test.stat'
                with file.open('a') as stream:
                    for day in (23,24):
                        stamp=f'202611{day}_000000'
                        header=f'V12.0.1 hrrr test 120000 {stamp} {stamp} 000000 {stamp} {stamp} PTYPE - Z0 PRWE - Z0 OBS CONUS BILIN 4 >=1,>=2,>=3,>=4 >=1,>=2,>=3,>=4 NA 0.05 MCTC'
                        stream.write(header+' 25 5 '+' '.join(['1']*25)+' 0\n')
            raw,_=load_family(cfg,'grid2obs',root/'tables')
            self.assertEqual(len(raw),4)
            result,meta=next(prepare_figures(prepare(raw),cfg,next(requests(cfg))))
            self.assertEqual(set(result.X),{1.,2.,3.,4.})
            self.assertEqual(meta['source_line_type'],'MCTC')
            self.assertTrue(np.allclose(result.VALUE,0.2))
            cfg['plots'][0]['thresholds']=['rain','freezing rain']
            result,_=next(prepare_figures(prepare(raw),cfg,next(requests(cfg))))
            self.assertEqual(set(result.X),{1.,3.})

    def test_equivalent_ccpa_metadata(self):
        from ush.plots.ingestion import load_family, inspect_family
        from ush.plots.selection import prepare
        from ush.plots.plot_specs import requests, prepare_figures
        from ush.plots.formatting.labels import conversion
        from contextlib import redirect_stdout
        import io
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); cfg=resolve(fixture(root))
            cfg['plots']=[dict(type='perfdiag',family='precip',observation='ccpa',variables=['APCP_24'],forecast_hours=[24])]
            file=root/'control'/'test.stat'
            file.write_text(file.read_text().replace('APCP kg/m^2 A24','APCP_24 kg/m^2 A24'))
            file=root/'experiment'/'test.stat'
            file.write_text(file.read_text().replace('APCP kg/m^2 A24','APCP mm A24').replace(' CCPA ',' 24hrCCPA '))
            log=io.StringIO()
            with redirect_stdout(log): inspect_family(cfg,'precip',root/'tables')
            self.assertIn('>=25.4 mm (display: >=1 in)',log.getvalue())
            raw,_=load_family(cfg,'precip',root/'tables')
            figures=list(prepare_figures(prepare(raw),cfg,next(requests(cfg))))
            self.assertEqual(len(figures),1)
            result,meta=figures[0]
            self.assertEqual(set(result.DATASET_ID),{'control','experiment'})
            self.assertEqual(set(result.X),{2.54,25.4})
            self.assertTrue((result.FORECAST_COUNT==2).all())
            self.assertEqual(meta['FCST_UNITS'],'kg/m^2')
            self.assertEqual(meta['OBTYPE'],'CCPA')
            self.assertEqual(meta['FCST_VAR'],'APCP_24')
            self.assertEqual(conversion({'FCST_VAR':'ASNOW_24','FCST_UNITS':'mm'},{}),(1.,0.,'mm'))
            self.assertEqual(conversion({'FCST_VAR':'APCP','FCST_UNITS':'mm'}, {'unit_conversion':False}),(1.,0.,'mm'))

    def test_perfdiag_event_counts_and_layout(self):
        import matplotlib.pyplot as plt
        from ush.plots.aggregation import event_count
        from ush.plots.renderers.diagrams import performance
        from ush.plots.formatting.style import rc_settings, model_styles
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            spec=dict(type='perfdiag',appearance=cfg['appearance'],processing=cfg['processing'])
            rows=[]
            for name, count in [('control',3),('experiment',2)]:
                for x in (1,2):
                    for metric in ('SR','POD'):
                        rows.append(dict(DATASET_ID=name,X=x,METRIC=metric,VALUE=.5,EVENT_COUNT=4 if x==1 else count))
            data=pd.DataFrame(rows)
            with plt.rc_context(rc_settings(spec['appearance'],'perfdiag')):
                fig,ax=performance(data,cfg,spec,dict(FCST_VAR='PTYPE',source_line_type='MCTC'),model_styles(cfg))
                self.assertEqual([text.get_text() for text in ax.get_legend().get_texts()][:2],['Rain (4)','Snow (2–3)'])
                self.assertEqual(ax.get_legend().numpoints,1)
                self.assertAlmostEqual(ax.get_position().x1, .77)
                plt.close(fig)
            g=pd.DataFrame(dict(INIT=[1,1,2,3],VALID=[2,2,3,4],LEAD_HOURS=[1]*4,FY_OY=[1,2,0,0],FN_OY=[0,0,1,0]))
            self.assertEqual(event_count(g,'CTC'),2)

    def test_line_axis_and_ceiling_labels(self):
        import matplotlib.pyplot as plt
        from ush.plots.formatting.axes import metric_axis, tick_formatter
        from ush.plots.formatting.labels import threshold_labels, title, dependent_label
        from ush.plots.formatting.style import rc_settings, model_styles, decorate
        from ush.plots.renderers.line import render
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            spec=dict(type='threshmean',family='grid2obs',observation='metar',variable='HGT',
                      metrics=['CSI'],appearance=cfg['appearance'],processing=cfg['processing'])
            meta=dict(FCST_VAR='HGT',OBS_VAR='CEILING',FCST_LEV='L0',OBS_LEV='L0',FCST_UNITS='gpm',
                      THRESHOLD_OP='<',VX_MASK='CONUS')
            native_thresholds=[152,305,914,1524,3048]
            labels=['<0.5','<1.0','<3.0','<5.0','<10.0']
            self.assertEqual(threshold_labels(native_thresholds,meta,spec['appearance']),labels)
            self.assertEqual(len(set(threshold_labels([152,153],meta,spec['appearance']))),2)
            self.assertEqual(threshold_labels([152],meta,{'unit_conversion':False}),['<152'])
            self.assertIn('Cloud Ceiling Height (kft)',title(cfg,spec,meta))
            data=pd.DataFrame([dict(DATASET_ID=d,X=x,METRIC='CSI',VALUE=v,EVENT_COUNT=3,FORECAST_COUNT=4)
                               for d in cfg['datasets'] for x,v in zip(native_thresholds,[.15,.25,.55,.65,.72])])
            with plt.rc_context(rc_settings(spec['appearance'],'threshmean')):
                fig,ax=render(data,cfg,spec,meta,model_styles(cfg)); decorate(fig,ax,cfg,spec); fig.canvas.draw()
                self.assertEqual([t.get_text() for t in ax.get_xticklabels()],labels)
                self.assertEqual(ax.get_xlabel(),'Forecast Threshold (kft)')
                self.assertTrue(len(ax.xaxis.get_minorticklocs())>0)
                self.assertTrue(len(ax.yaxis.get_minorticklocs())>0)
                np.testing.assert_allclose(ax.lines[0].get_xdata(),np.asarray(native_thresholds)/304.8)
                self.assertLess(ax.get_xlim()[0],152/304.8)
                self.assertGreater(ax.get_xlim()[1],10.)
                self.assertLess(ax.get_xlim()[1],10.2)
                self.assertEqual([t.get_text() for t in ax.texts].count('3'),5)
                self.assertIn('#EVENTS',[t.get_text() for t in ax.texts]); plt.close(fig)
                fig,ax=plt.subplots(); metric_axis(ax,'ME',[-.59,1.21],{})
                ticks=ax.get_yticks(); step=ticks[1]-ticks[0]
                self.assertTrue(np.allclose(ticks/step,np.round(ticks/step)))
                self.assertEqual(tick_formatter(.2)(-1.11e-16,0),'0.0')
                self.assertEqual(tick_formatter(.05)(3.35,0),'3.35')
                plt.close(fig)

    def test_timeseries_cape_pair_and_gaps(self):
        import matplotlib.pyplot as plt
        from ush.plots.formatting.labels import dependent_label
        from ush.plots.formatting.style import rc_settings, model_styles, decorate
        from ush.plots.renderers.line import render
        from ush.plots.selection import time_slots
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            cfg['dates']=dict(by='init',start='20260911',end='20261209')
            spec=dict(type='timeseries',family='grid2obs',observation='raob',variable='SBCAPE',
                      metrics=['FBAR','OBAR'],init_hours=[0],forecast_hours=[12],
                      appearance=cfg['appearance'],processing=cfg['processing'])
            meta=dict(FCST_VAR='CAPE',OBS_VAR='CAPE',FCST_LEV='L0',FCST_UNITS='J/kg',actual_init_hours=[0])
            slots=time_slots(cfg['dates'],spec,[0]); self.assertEqual(len(slots),90)
            self.assertEqual(time_slots(cfg['dates'],dict(spec,valid_hours=[0]),[0]),[])
            data=pd.DataFrame([dict(DATASET_ID=d,X=x,METRIC=m,VALUE=(i%7)*200 if m=='FBAR' else (i%4)*100,
                                    EVENT_COUNT=np.nan,FORECAST_COUNT=1)
                               for d in cfg['datasets'] for i,x in enumerate(slots) if i!=4 for m in spec['metrics']])
            with plt.rc_context(rc_settings(spec['appearance'],'timeseries')):
                fig,ax=render(data,cfg,spec,meta,model_styles(cfg)); decorate(fig,ax,cfg,spec); fig.canvas.draw()
                self.assertEqual(ax.get_ylim()[0],0.)
                self.assertEqual(ax.get_xlabel(),'Initialization Date')
                self.assertEqual(ax.get_ylabel(),'Convective Available Potential Energy (J/kg)')
                ticklabels=[t.get_text() for t in ax.get_xticklabels()]
                self.assertTrue(all(t.startswith('00Z ') for t in ticklabels))
                self.assertGreaterEqual(len(ticklabels),6); self.assertLessEqual(len(ticklabels),12)
                self.assertGreater(len(ax.xaxis.get_minorticklocs()),60)
                self.assertEqual(len(ax.lines),3)  # two forecasts, one common OBAR
                self.assertTrue(np.isnan(ax.lines[0].get_ydata()[4]))
                self.assertEqual([t.get_text() for t in ax.get_legend().get_texts()][:2],['FBAR','OBAR'])
                self.assertEqual([t.get_text() for t in ax.texts].count('1'),89)
                plt.close(fig)
                # Different matched observations must not be silently averaged.
                data.loc[(data.DATASET_ID=='experiment')&(data.METRIC=='OBAR'),'VALUE']+=1
                fig,ax=render(data,cfg,spec,meta,model_styles(cfg)); self.assertEqual(len(ax.lines),4); plt.close(fig)

    def test_preflight(self):
        from scripts.plots.run import check_requests
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            check_requests(cfg)
            cfg['plots'][0]['metrics']=['NOT_A_METRIC']
            with self.assertRaises(ValueError): check_requests(cfg)
            cfg['plots'][0]['metrics']=['RMSE']
            cfg['plots'][0]['init_hours']=[24]
            with self.assertRaises(ValueError): check_requests(cfg)

    def test_severe_ppf_header_and_selection(self):
        from ush.plots.plot_specs import requests, prepare_figures
        from ush.plots.pruning import HeaderFilter
        from ush.plots.selection import prepare
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); cfg=resolve(fixture(root))
            cfg['plots']=[dict(type='fhrmean',family='severe',observation='lsr',variables=['SSPF'],metrics=['FBIAS'],line_type='NBRCTC',interp_methods=['NBRHD_SQUARE'],neighborhood_widths=[1],thresholds=['>=0.05'],forecast_hours=[24])]
            spec=next(requests(cfg))
            self.assertEqual(spec['variable'],'Prob_MXUPHL25_A24_geHWT')
            prefix=tuple(HEADER.split())
            row='V12.0.1 hrrr test 240000 20261123_120000 20261123_120000 000000 20261123_120000 20261123_120000 Prob_MXUPHL25_A24_geHWT decimal A1 LSR_PPF decimal *,* PPF CONUS NBRHD_SQUARE 1 >=0.05 >=0.05 >=0.5 0.05 NBRCTC'.split()
            self.assertTrue(HeaderFilter(cfg,[spec],cfg['datasets']['control'])(prefix,row,'NBRCTC'))
            data=prepare(pd.DataFrame([dict(zip(prefix,row),DATASET_ID=d,TOTAL=100,FY_OY=5,FY_ON=5,FN_OY=15,FN_ON=75) for d in cfg['datasets']]))
            result,meta=next(prepare_figures(data,cfg,spec))
            self.assertEqual(meta['OBTYPE'],'PPF')
            self.assertTrue(np.allclose(result.VALUE,.5))

    def test_snowfall_rap_metadata(self):
        from ush.plots.plot_specs import requests,prepare_figures
        from ush.plots.selection import prepare
        from ush.plots.normalization import normalize_snowfall
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            cfg['plots']=[dict(type='threshmean',family='snowfall',observation='nohrsc',variables=['ASNOW_06'],metrics=['FBIAS'],line_type='CTC',interp_methods=['NEAREST'],forecast_hours=[24])]
            spec=next(requests(cfg))
            base='V12.0.1 hrrr test 240000 20261123_120000 20261123_120000 000000 20261123_120000 20261123_120000 ASNOW_06 m Z0 ASNOW m A06 NOHRSC CONUS NEAREST 1 >=0.0254 >=0.0254 NA 0.05 CTC'.split()
            first=dict(zip(HEADER.split(),base),DATASET_ID='control',TOTAL=100,FY_OY=10,FY_ON=5,FN_OY=5,FN_ON=80)
            second=dict(first,DATASET_ID='experiment',FCST_VAR='ASNOW_A06',OBTYPE='06hrNOHRSC')
            data=prepare(pd.DataFrame([first,second]))
            result,meta=next(prepare_figures(data,cfg,spec))
            self.assertEqual(meta['OBTYPE'],'NOHRSC')
            self.assertEqual(set(result.DATASET_ID),set(cfg['datasets']))
            self.assertTrue(np.allclose(result.VALUE,1.))
            different=data.copy(); different.loc[1,'OBS_UNITS']='mm'
            self.assertEqual(normalize_snowfall(different,'snowfall').iloc[1].OBTYPE,'06hrNOHRSC')

    def test_discovery_cli_and_typo(self):
        from scripts.plots.run import main, check_requests
        from contextlib import redirect_stdout
        import io
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); request=fixture(root); cfg=resolve(request)
            cfg['plots'][0]['neighborhoods']=[1]
            with self.assertRaisesRegex(ValueError,'did you mean neighborhood_widths'): check_requests(cfg)
            out=io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(['list']),0)
                self.assertEqual(main(['describe','severe']),0)
                self.assertEqual(main(['inspect',str(request),'--available']),0)
            self.assertIn('plot list settings',out.getvalue())
            self.assertIn('NBRHD_SQUARE',out.getvalue())
            self.assertIn('SL1L2 TMP/TMP',out.getvalue())

    def test_pbs_name(self):
        from scripts.plots.run import pbs_name
        self.assertEqual(pbs_name('sample1'),'vrp_sample1')
        self.assertLessEqual(len(pbs_name('very_long_experiment_a')),15)
        self.assertNotEqual(pbs_name('very_long_experiment_a'),pbs_name('very_long_experiment_b'))

    def test_fhrmean_counts_with_different_forecast_horizons(self):
        import matplotlib.pyplot as plt
        from ush.plots.equalization import equalize, CASE
        from ush.plots.aggregation import aggregate
        from ush.plots.renderers.line import render
        from ush.plots.formatting.style import rc_settings, model_styles
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            spec=dict(type='fhrmean',family='severe',observation='lsr',
                      variable='Prob_MXUPHL25_A24_geHWT',metrics=['FBIAS'],
                      forecast_hours=[24,36,48,60,72,84],
                      appearance=cfg['appearance'],processing=cfg['processing'])
            meta=dict(FCST_VAR='Prob_MXUPHL25_A24_geHWT',OBS_VAR='LSR_PPF',
                      FCST_LEV='A1',FCST_UNITS='decimal')
            rows=[]
            # At shared leads, exclude the extra control case. At longer
            # leads, retain all control cases, with no data at F072.
            for lead,n_control,n_exp in [(24,4,3),(36,3,2),(48,2,1),(60,4,0),(72,0,0),(84,2,0)]:
                for ident,n in [('control',n_control),('experiment',n_exp)]:
                    for i in range(n):
                        case=dict.fromkeys(CASE,'same')
                        case.update(INIT=i,VALID=i,LEAD_HOURS=lead)
                        rows.append(dict(case,DATASET_ID=ident,X=lead,TOTAL=100,
                                         FY_OY=5,FY_ON=5,FN_OY=15,FN_ON=75))
            selected=equalize(pd.DataFrame(rows),list(cfg['datasets']))
            result=aggregate(selected,'NBRCTC',['FBIAS'],spec['processing'])
            self.assertEqual(result[result.DATASET_ID=='control'].set_index('X').FORECAST_COUNT.to_dict(),
                             {24:3,36:2,48:1,60:4,84:2})
            self.assertTrue(np.allclose(result.VALUE,.5))
            with plt.rc_context(rc_settings(spec['appearance'],'fhrmean')):
                fig,ax=render(result,cfg,spec,meta,model_styles(cfg))
                counts={t.xy[0]:t.get_text() for t in ax.texts if t.get_text()!='#SAMPLES'}
                self.assertEqual(counts,{24:'3',36:'2',48:'1',60:'4',84:'2'})
                self.assertIn('#SAMPLES',[t.get_text() for t in ax.texts])
                plt.close(fig)
                # If two available aggregates disagree, retain the range.
                result.loc[(result.DATASET_ID=='experiment')&(result.X==24),'FORECAST_COUNT']=2
                fig,ax=render(result,cfg,spec,meta,model_styles(cfg))
                counts={t.xy[0]:t.get_text() for t in ax.texts if t.get_text()!='#SAMPLES'}
                self.assertEqual(counts[24],'2–3')
                plt.close(fig)

    def test_vector_line_type_and_pipeline(self):
        from ush.plots.plot_specs import requests, candidate_types
        from scripts.plots.run import check_requests
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); path=fixture(root); raw=yaml.safe_load(path.read_text())
            raw['plots']=[dict(type='vertprof',family='grid2obs',observation='raob',variables=['UGRD_VGRD'],metrics=['BCRMSE_ME'],forecast_hours=[24],interp_methods=['BILIN']),
                          dict(type='vhrmean',family='grid2obs',observation='metar',variables=['UGRD_VGRD10m'],metrics=['BCRMSE_ME'],forecast_hours=[24],interp_methods=['BILIN'])]
            path.write_text(yaml.safe_dump(raw))
            cfg=resolve(path); check_requests(cfg)
            specs=list(requests(cfg))
            for spec in specs:
                self.assertEqual(candidate_types(spec),['VL1L2'])
                with self.assertRaisesRegex(ValueError,'VL1L2'):
                    candidate_types(dict(spec,line_type='SL1L2'))
            # Use actual MET vector header names and a nontrivial set of
            # sufficient moments, with independent surface and upper levels.
            table=root/'tables/met_header_columns_V12.0.txt'
            with table.open('a') as f:
                f.write(f'\nV12.0 : STAT : VL1L2 : {HEADER} TOTAL UFBAR VFBAR UOBAR VOBAR UVFOBAR UVFFBAR UVOOBAR\n')
            for ident in ('control','experiment'):
                stat=root/ident/'test.stat'
                rows=[]
                for line in stat.read_text().splitlines():
                    parts=line.split()
                    if len(parts)<24 or parts[23]!='SL1L2' or parts[3]!='240000': continue
                    if parts[11]=='Z2': parts[11]=parts[14]='Z10'
                    parts[9]=parts[12]='UGRD_VGRD'; parts[10]=parts[13]='m/s'; parts[23]='VL1L2'
                    rows.append(' '.join(parts[:24]+['100','3','4','2','3','20','32','25']))
                stat.write_text(stat.read_text()+'\n'.join(rows)+'\n')
            run(cfg,'run')
            out=root/'output/test'; manifest=json.loads((out/'jobs/manifest.json').read_text())
            self.assertEqual(len(manifest['entries']),2)
            for entry in manifest['entries']:
                data=pd.read_csv(out/'plot_data'/f'{entry["name"]}.csv')
                self.assertTrue(np.allclose(data[data.METRIC=='ME'].VALUE,np.sqrt(32)-5))
                self.assertTrue(np.allclose(data[data.METRIC=='BCRMSE'].VALUE,np.sqrt(15)))
            raw['datasets']['control']['init_hour_shift']=-3
            path.write_text(yaml.safe_dump(raw))
            with self.assertRaisesRegex(ValueError,'use init_shift_hours'):
                resolve(path)

    def test_vertical_counts_and_accumulation_title(self):
        import matplotlib.pyplot as plt
        from ush.plots.renderers.line import render
        from ush.plots.formatting.style import rc_settings, model_styles
        from ush.plots.formatting.labels import title
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            spec=dict(type='vertprof',family='grid2obs',observation='raob',variable='SPFH',metrics=['BCRMSE','ME'],appearance=cfg['appearance'],processing=cfg['processing'])
            meta=dict(FCST_VAR='SPFH',FCST_UNITS='g/kg',OBS_VAR='SPFH')
            rows=[dict(DATASET_ID=ident,X=x,METRIC=m,VALUE=v,FORECAST_COUNT=n,EVENT_COUNT=np.nan)
                  for ident,n in [('control',89),('experiment',88)] for x in (300,500,700,850,925,1000) for m,v in [('BCRMSE',1.),('ME',-.1)]]
            with plt.rc_context(rc_settings(spec['appearance'],'vertprof')):
                fig,ax=render(pd.DataFrame(rows),cfg,spec,meta,model_styles(cfg))
                self.assertEqual({a.xy[1]:a.get_text() for a in ax.texts if a.get_text()!='#SAMPLES'}, {x:'88–89' for x in (300,500,700,850,925,1000)})
                self.assertTrue(all(a.xy[0]==1 for a in ax.texts))
                plt.close(fig)
            snow=dict(spec,type='threshmean',family='snowfall',variable='ASNOW_06',metrics=['FBIAS'],observation='nohrsc')
            smeta=dict(meta,FCST_VAR='ASNOW_06',FCST_UNITS='m',OBS_VAR='ASNOW_06',OBS_LEV='A6',actual_leads=[36,42,48])
            self.assertIn('Forecast Hours 36–48 (coverage 30–48)',title(cfg,snow,smeta))
            self.assertIn('Forecast Hours 30–48 (coverage 24–48)',title(cfg,snow,dict(smeta,actual_leads=[30,36,42,48])))
            self.assertNotIn('(coverage ',title(cfg,snow,dict(smeta,actual_leads=[36,48])))
            self.assertNotIn('(coverage ',title(cfg,snow,dict(smeta,actual_leads=[36,37,38])))
            self.assertNotIn('(coverage ',title(cfg,snow,dict(smeta,actual_leads=[36])))

    def test_plan_readable_output(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            with redirect_stdout(io.StringIO()) as buf:
                run(cfg,'plan')
            self.assertIn('Input STAT files',buf.getvalue())
            self.assertIn('\n  first: ',buf.getvalue())
            self.assertIn('\n  last:  ',buf.getvalue())
            self.assertIn('Ready to submit.',buf.getvalue())

    def test_mslp_model_products(self):
        from ush.plots.plot_specs import requests, prepare_figures
        from ush.plots.selection import prepare
        from ush.plots.normalization import normalize_mslp
        from ush.plots.formatting.labels import title
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            cfg['plots']=[dict(type='vhrmean',family='grid2obs',observation='metar',variables=['MSLP'],metrics=['BCRMSE_ME'],forecast_hours=[24],line_type='SL1L2')]
            spec=next(requests(cfg))
            base='V12.0.1 hrrr test 240000 20261123_120000 20261123_120000 000000 20261123_120000 20261123_120000 MSLET hPa Z0 PRMSL hPa Z0 ADPSFC CONUS BILIN 4 NA NA NA 0.05 SL1L2'.split()
            first=dict(zip(HEADER.split(),base),DATASET_ID='control',TOTAL=100,FBAR=1002.,OBAR=1000.,FOBAR=1002000.,FFBAR=1004005.,OOBAR=1000000.)
            second=dict(first,DATASET_ID='experiment',FCST_VAR='MSLMA',FBAR=1003.,FOBAR=1003000.,FFBAR=1006013.)
            data=prepare(pd.DataFrame([first,second]))
            result,meta=next(prepare_figures(data,cfg,spec))
            self.assertEqual(meta['FCST_VAR'],'MSLP')
            self.assertEqual(data.FCST_VAR.tolist(),['MSLET','MSLMA'])
            self.assertEqual(result[result.METRIC=='ME'].set_index('DATASET_ID').VALUE.to_dict(),{'control':2.,'experiment':3.})
            self.assertEqual(result[result.METRIC=='BCRMSE'].set_index('DATASET_ID').VALUE.to_dict(),{'control':1.,'experiment':2.})
            self.assertIn('Mean Sea Level Pressure (hPa)',title(cfg,spec,meta))
            self.assertNotIn('Surface Mean Sea Level Pressure',title(cfg,spec,meta))
            different=data.copy(); different.loc[1,'OBS_UNITS']='Pa'
            self.assertEqual(normalize_mslp(different,spec,'SL1L2').iloc[1].FCST_VAR,'MSLMA')
            self.assertEqual(normalize_mslp(data,dict(spec,variable='MSLET'),'SL1L2').FCST_VAR.tolist(),['MSLET','MSLMA'])
            self.assertEqual(normalize_mslp(data,spec,'SL1L2').SOURCE_FCST_VAR.tolist(),['MSLET','MSLMA'])

    def test_plan_warning_and_error_summary(self):
        import io
        from contextlib import redirect_stdout
        from scripts.plots.run import main
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); path=fixture(root); raw=yaml.safe_load(path.read_text())
            raw['plots']=[dict(type='vhrmean',family='grid2obs',observation='metar',variables=['CUSTOM'],metrics=['RMSE'])]
            path.write_text(yaml.safe_dump(raw))
            cfg=resolve(path)
            with redirect_stdout(io.StringIO()) as buf:
                run(cfg,'plan')
            self.assertIn('Errors: 0   Warnings: 2',buf.getvalue())
            self.assertIn('Preflight passed with warnings',buf.getvalue())
            (root/'output/test.submission').mkdir(parents=True)
            (root/'experiment/test.stat').unlink()
            with redirect_stdout(io.StringIO()) as buf:
                with self.assertRaisesRegex(ValueError,'Preflight failed'):
                    run(cfg,'plan')
            self.assertIn('Errors: 1   Warnings: 2   Blockers: 1',buf.getvalue())
            self.assertIn('Choose a new name',buf.getvalue())
            self.assertIn('experiment/grid2obs: unavailable',buf.getvalue())
            raw['plots'][0]['variables']=['UGRD_VGRD10m']
            raw['plots'][0]['line_type']='SL1L2'
            raw['plots'][0]['metrics']=['BCRMSE_ME']
            path.write_text(yaml.safe_dump(raw))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(['plan',str(path)]),1)

    def test_submission_blocker_only(self):
        import io
        from contextlib import redirect_stdout
        from scripts.plots.run import main
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); path=fixture(root)
            out=root/'output/test'; out.mkdir(parents=True)
            sentinel=out/'preserve.txt'; sentinel.write_text('old result')
            with redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(main(['plan',str(path)]),1)
            self.assertIn('Errors: 0   Warnings: 0   Blockers: 1',buf.getvalue())
            self.assertIn('Submission blocked.',buf.getvalue())
            self.assertEqual(sentinel.read_text(),'old result')

    def test_roc_bin_counts_and_style(self):
        import matplotlib.pyplot as plt
        from ush.plots.aggregation import roc
        from ush.plots.renderers.diagrams import roc as render_roc
        from ush.plots.formatting.style import rc_settings,model_styles
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            rows=[dict(DATASET_ID=ident,N_THRESH=3,TOTAL=100,THRESH_1=0.,THRESH_2=.02,THRESH_3=1.,OY_1=7,OY_2=3,ON_1=89,ON_2=1,INIT='20261101',VALID='20261102',LEAD_HOURS=24)
                  for ident in cfg['datasets']]
            df=pd.DataFrame(rows); scores=roc(df)
            self.assertTrue(np.allclose(scores[scores.X==.02].POD,.3))
            self.assertTrue(np.allclose(scores[scores.X==.02].POFD,1/90))
            self.assertTrue((scores[scores.X==0].POD==1).all())
            self.assertTrue((scores[scores.X==1].POFD==0).all())
            with self.assertRaisesRegex(ValueError,'do not sum to TOTAL'):
                roc(df.assign(TOTAL=101))
            with self.assertRaisesRegex(ValueError,'finite and nonnegative'):
                roc(df.assign(OY_1=np.nan))
            with plt.rc_context(rc_settings(cfg['appearance'],'roc')):
                fig,ax=render_roc(scores,cfg,{}, {},model_styles(cfg))
                reference=ax.lines[-1]
                self.assertEqual(reference.get_linestyle(),'--')
                self.assertEqual(ax.lines[1].get_markeredgecolor(),'white')
                self.assertLess(ax.lines[0].get_zorder(),reference.get_zorder())
                self.assertGreater(ax.lines[1].get_zorder(),reference.get_zorder())
                plt.close(fig)

    def test_vertical_legend_full_size_and_bounds(self):
        from unittest.mock import patch
        from matplotlib.figure import Figure
        from ush.plots.renderers import render
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); path=fixture(root); raw=yaml.safe_load(path.read_text())
            raw.pop('datasets'); raw['dataset_defaults']={'root':str(root)}
            raw['models']={m:{} for m in ['rrfs','rrfsmem1','rrfsmem2','rrfsmem3','rrfsmem4','rrfsmem5','hrrr','rap']}
            raw['models']['rap']['init_shift_hours']=-3
            raw['dates']['by']='init'; path.write_text(yaml.safe_dump(raw))
            cfg=resolve(path)
            spec=dict(type='vertprof',family='grid2obs',observation='raob',variable='UGRD_VGRD',metrics=['BCRMSE','ME'],appearance=cfg['appearance'],processing=cfg['processing'],init_hours=[0])
            meta=dict(FCST_VAR='UGRD_VGRD',OBS_VAR='UGRD_VGRD',FCST_UNITS='m/s',VX_MASK='CONUS',actual_leads=[12])
            rows=[dict(DATASET_ID=ident,X=x,METRIC=m,VALUE=v,FORECAST_COUNT=89,EVENT_COUNT=np.nan)
                  for ident in cfg['datasets'] for x in [50,100,150,200,250,300,400,500,700,850,925,1000]
                  for m,v in [('BCRMSE',3.),('ME',-.5)]]
            original=Figure.savefig
            def check(fig,*args,**kwargs):
                fig.canvas.draw()
                legend=fig.axes[0].get_legend()
                bounds=legend.get_window_extent(fig.canvas.get_renderer())
                self.assertGreaterEqual(bounds.y0,4)
                self.assertGreaterEqual(bounds.x0,4)
                self.assertLessEqual(bounds.x1,fig.bbox.width-4)
                self.assertEqual(len(legend.get_texts()),10)
                self.assertTrue(all(t.get_fontsize()==17 for t in legend.get_texts()))
                return original(fig,*args,**kwargs)
            with patch.object(Figure,'savefig',check):
                render(pd.DataFrame(rows),cfg,spec,meta,root/'profile.png')

    def test_dense_pressure_sample_labels_align_without_overlap(self):
        import matplotlib.pyplot as plt
        from ush.plots.renderers.line import render
        from ush.plots.formatting.style import rc_settings, model_styles
        with tempfile.TemporaryDirectory() as temp:
            cfg=resolve(fixture(Path(temp)))
            spec=dict(type='vertprof',family='grid2obs',observation='raob',variable='TMP',
                      metrics=['RMSE'],appearance=cfg['appearance'],processing=cfg['processing'])
            meta=dict(FCST_VAR='TMP',FCST_UNITS='K',OBS_VAR='TMP')
            levels=[10,20,30,50,70]+list(range(100,1001,25))
            rows=[dict(DATASET_ID=ident,X=x,METRIC='RMSE',VALUE=1.,
                       FORECAST_COUNT=1,EVENT_COUNT=np.nan)
                  for ident in cfg['datasets'] for x in levels]
            with plt.rc_context(rc_settings(spec['appearance'],'vertprof')):
                fig,ax=render(pd.DataFrame(rows),cfg,spec,meta,model_styles(cfg))
                fig.canvas.draw()
                annotations=[t for t in ax.texts if t.get_text()!='#SAMPLES']
                self.assertEqual({t.xy[1] for t in annotations},set(ax.get_yticks()))
                self.assertLess(len(annotations),len(levels))
                self.assertEqual(len(ax.lines[0].get_ydata()),len(levels))
                bounds=[t.get_window_extent(fig.canvas.get_renderer()) for t in annotations]
                self.assertFalse(any(a.overlaps(b) for i,a in enumerate(bounds)
                                     for b in bounds[i+1:]))
                plt.close(fig)

    def test_neighborhood_labels_fit(self):
        import matplotlib.pyplot as plt
        from ush.plots.formatting.style import rc_settings
        from ush.plots.formatting.axes import discrete_axis
        widths=[1,3,5,7,9,11,13,17,21,25,31,35,39,43,47,53,57,63]
        with plt.rc_context(rc_settings({},'nbrscale')):
            fig,ax=plt.subplots(); discrete_axis(ax,widths,fit_labels=True)
            self.assertEqual(list(ax.get_xticks()),widths)
            plt.close(fig)
        with plt.rc_context(rc_settings({'rc':{'figure.figsize':(5,4)}},'nbrscale')):
            fig,ax=plt.subplots(); discrete_axis(ax,widths,fit_labels=True)
            self.assertLess(len(ax.get_xticks()),len(widths))
            self.assertEqual(list(ax.get_xticks())[-1],63)
            plt.close(fig)

    def test_equalization_failure(self):
        from ush.plots.equalization import equalize, CASE
        base={k:'same' for k in CASE}; rows=[dict(base,DATASET_ID='a',X=24),dict(base,DATASET_ID='b',X=24,INIT='different')]
        with self.assertRaisesRegex(ValueError,'common cases=0'):
            equalize(pd.DataFrame(rows),['a','b'])

if __name__=='__main__': unittest.main()
