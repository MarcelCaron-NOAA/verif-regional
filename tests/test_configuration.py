"""Configuration compatibility and cross-workflow integration tests."""
from copy import deepcopy
import datetime as dt
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO

import pandas as pd
import yaml

from ush.configuration import (read_yaml, verification_cases, integer_choices,
                               time_pairs, normalize_schedule)
from ush.plots.configuration import resolve as plot_resolve
from ush.plots.ingestion import discover, load_family
from ush.plots.selection import prepare, select
from ush.plots.plot_specs import requests
from ush.plots.formatting.labels import title
from ush.plots.formatting.filenames import plot_filename
from ush.stats.configuration import resolve as stats_resolve
from ush.stats.observation_prep import apply_defaults, resolve_task
from ush.stats.radar_tasks import build_radar_task
from scripts.plots.run import run
from drivers import driver
from test_plotting import fixture


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def write(self,name,obj):
        p=self.root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(yaml.safe_dump(obj,sort_keys=False))
        return p

    def test_dates_and_schedules(self):
        self.assertEqual(integer_choices([0,{'start':3,'end':9,'step':3}]),[0,3,6,9])
        dates={'by':'valid','days':['20261201',{'start':'20261203','end':'20261205','step':2}]}
        selection={'forecast_hours':{'by':'valid',0:[3,24],12:[12]},'init_hours':[0,21]}
        cases=verification_cases(dates,selection)
        self.assertEqual(cases[:3],[('20261130',0,24),('20261130',21,3),('20261201',0,12)])
        self.assertEqual(len(cases),9)
        self.assertEqual(time_pairs({'forecast_hours':{0:[6],12:[24]}}),[(0,6,6),(12,12,24)])
        self.assertEqual(normalize_schedule({'by':'valid',0:[24]}),{'by':'valid','0':[24]})
        with self.assertRaises(ValueError): integer_choices([0,False])
        with self.assertRaises(ValueError): time_pairs({'init_hours':[12],'forecast_hours':{0:[6]}})
        with self.assertRaises(ValueError): integer_choices([0,{'start':0,'end':3}])

    def test_duplicate_and_wrong_workflow(self):
        p=self.root/'duplicate.yaml';p.write_text('name: first\nname: second\n')
        with self.assertRaisesRegex(ValueError,'Duplicate YAML'):read_yaml(p)
        p.write_text('name: plot\nplotting: []\n')
        with self.assertRaisesRegex(ValueError,'driver.py plot'):stats_resolve(p,read_yaml(p),'plan')
        p.write_text('verification: {}\n')
        with self.assertRaisesRegex(ValueError,'verification use driver.py stats'):plot_resolve(p)
        p.write_text('a: &base {name: a}\nb: {<<: *base, name: b}\n')
        self.assertEqual(read_yaml(p)['b']['name'],'b')

    def test_old_new_eight_plots_exact(self):
        p=fixture(self.root); raw=read_yaml(p)
        previous=plot_resolve(p)
        with redirect_stdout(StringIO()): run(previous,'aggregate')
        new=deepcopy(raw)
        new['name']='canonical'
        new['models']=new.pop('datasets')
        new['dataset_defaults']['source']='custom'
        new['dataset_defaults']['use_name']=new['dataset_defaults'].pop('model')
        new['plotting']=new.pop('plots')
        for plot in new['plotting']:
            plot['overrides']={'selection':{'forecast_hours':plot.pop('forecast_hours')}}
        canonical=plot_resolve(self.write('canonical.yaml',new))
        with redirect_stdout(StringIO()):run(canonical,'aggregate')
        one=self.root/'output/test/plot_data'; two=self.root/'output/canonical/plot_data'
        self.assertEqual(len(list(one.glob('*.csv'))),8)
        self.assertEqual({p.name:p.read_bytes() for p in one.glob('*.csv')},
                         {p.name:p.read_bytes() for p in two.glob('*.csv')})

    def test_plot_schedule_native_custom_and_subsets(self):
        p=fixture(self.root);raw=read_yaml(p)
        # Duplicate grid2obs fixture rows at a second nominal init cycle.
        # Each cycle then has both leads, allowing tests of exact pair filtering.
        first=self.root/'control/test.stat'
        lines=first.read_text().splitlines()
        def shift(line):
            return re.sub(r'\d{8}_\d{6}',lambda m:(dt.datetime.strptime(m[0],'%Y%m%d_%H%M%S')+dt.timedelta(hours=12)).strftime('%Y%m%d_%H%M%S'),line)
        first.write_text('\n'.join(lines+[shift(line) for line in lines if ' SL1L2 ' in line])+'\n')
        native=self.root/'native/verification/hrrr/case'
        (native/'work').mkdir(parents=True)
        (native/'manifest.json').write_text(json.dumps({'forecast_id':'hrrr','experiment':'verification','verification_case':'grid2obs'}))
        (native/'work/data.stat').write_bytes(first.read_bytes())
        evs=self.root/'evs/hrrr.20261123';evs.mkdir(parents=True)
        (evs/'evs.stats.hrrr.atmos.grid2obs.v20261123.stat').write_bytes(first.read_bytes())
        raw.pop('datasets')
        raw['dataset_defaults']={'source':'evs','root':str(self.root/'evs')}
        raw['models']={'hrrr':{},'control':{},'native':{'source':'verif_regional',
                        'root':str(native.parents[2]),'use_name':'hrrr'}}
        raw['dataset_definitions']={'control':{'files':[str(first)],'use_name':'hrrr',
                                                     'style':{'base':'hrrr','linestyle':'dashed'}}}
        raw['plots']=[dict(type='fhrmean',family='grid2obs',observation='metar',variables=['TMP2m'],
                           metrics=['RMSE'],overrides={'models':['control','native'],
                           'selection':{'forecast_hours':{'by':'init',0:[24],12:[12]}}}),
                       dict(type='fhrmean',family='grid2obs',observation='metar',variables=['TMP2m'],
                            metrics=['ME'],overrides={'models':['hrrr'],'selection':{'forecast_hours':[12]}})]
        raw['name']='mixed'
        cfg=plot_resolve(self.write('mixed.yaml',raw))
        self.assertEqual(cfg['datasets']['control']['source'],'custom')
        self.assertEqual(discover(cfg,'native','grid2obs'),[native/'work/data.stat'])
        frame,_=load_family(cfg,'grid2obs',cfg['runtime']['schema_dir'])
        prepared=prepare(frame)
        spec=next(requests(cfg))
        filtered=select(prepared,cfg,spec,'TMP2m','SL1L2')
        self.assertEqual(set(zip(filtered.INIT_HOUR,filtered.LEAD_HOURS)),{(0,24),(12,12)})
        with redirect_stdout(StringIO()):run(cfg,'run')
        out=self.root/'output/mixed'
        entries=json.loads((out/'jobs/manifest.json').read_text())['entries']
        self.assertEqual(len(entries),2)
        entry=entries[0]
        self.assertIn('byinit',entry['name'])
        self.assertIn('vary by init cycle',title(cfg,entry['spec'],entry['meta']))
        result=pd.read_csv(out/'plot_data'/f'{entry["name"]}.csv')
        self.assertEqual(set(result.DATASET_ID),{'control','native'})
        self.assertEqual(set(result.X),{12,24})
        self.assertEqual(len(list((out/'plots').glob('*.png'))),2)

    def test_native_ambiguous_and_unused_settings(self):
        p=fixture(self.root);raw=read_yaml(p)
        raw['dataset_defaults']={'source':'verif_regional','root':str(self.root/'native')}
        raw['datasets']={'hrrr':{}}
        for exp in ('a','b'):
            case=self.root/'native'/exp/'hrrr/case'
            (case/'work').mkdir(parents=True)
            (case/'manifest.json').write_text(json.dumps({'forecast_id':'hrrr','experiment':exp}))
            (case/'work/a.stat').write_text('x')
        cfg=plot_resolve(self.write('native.yaml',raw))
        with self.assertRaisesRegex(ValueError,'multiple verification requests'):discover(cfg,'hrrr','grid2obs')
        raw['datasets']['hrrr']['verification_request']='b'
        cfg=plot_resolve(self.write('native.yaml',raw))
        self.assertEqual(len(discover(cfg,'hrrr','grid2obs')),1)
        raw['processing']={'confidence_intervals':{'repetitons':10}}
        with self.assertRaisesRegex(ValueError,'did you mean repetitions'):
            plot_resolve(self.write('native.yaml',raw))

    def stats_config(self):
        machine=dict(name='TEST',scheduler='pbs',account='TEST',queue='dev',memory='1gb',walltime='00:10:00')
        machine['environment']={'setup_script':'env.sh','fix_root':str(self.root/'fix')}
        (self.root/'env.sh').write_text('#!/usr/bin/env bash\n')
        (self.root/'fix/masks').mkdir(parents=True,exist_ok=True)
        self.write('machine.yaml',machine)
        return dict(name='comparison',models={'rrfs_ctl':{'verification_profile':'rrfs','input':{'root':'ctl'}},
                       'rrfs_expr':{'verification_profile':'rrfs','input':{'root':'expr'},'overrides':{'selection':{'forecast_hours':[12]}}}},
                    dates={'by':'init','start':'20261215','end':'20261215'},
                    selection={'init_hours':[0],'forecast_hours':[6,12]},
                    verification={'grid2obs':{'metar':['TMP2m']}},
                    observations={'prepbufr':{'root':'obs'}},output={'root':'stats'},machine={'profile':'machine.yaml'})

    def test_multi_model_grid2obs_preflight_and_stage(self):
        raw=self.stats_config()
        p=self.write('stats.yaml',raw)
        evs=os.getenv('VERIF_REGIONAL_EVS_ROOT',str(driver.REPO/'evs'))
        if not (Path(evs)/'ush/cam').is_dir(): self.skipTest('EVS tree unavailable')
        for model,leads in [('ctl',[6,12]),('expr',[12])]:
            for lead in leads:
                f=self.root/model/f'rrfs.20261215/00/rrfs.t00z.2dfld.3km.f{lead:03d}.conus.grib2'
                f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(b'GRIB')
                o=self.root/f'obs/rrfs.20261215/rrfs.t{lead:02d}z.prepbufr.tm00'
                o.parent.mkdir(parents=True,exist_ok=True);o.write_bytes(b'BUFR')
        with patch.object(driver,'field_check',return_value='present'), redirect_stdout(StringIO()):
            self.assertEqual(driver.main(['stats','plan',str(p)]),0)
            with patch.object(driver.subprocess,'run') as qsub:
                self.assertEqual(driver.main(['stats','submit',str(p),'--max-submit','2']),1)
                qsub.assert_not_called()
                # Later model missing: no earlier model is submitted either.
                f.unlink()
                self.assertEqual(driver.main(['stats','submit',str(p)]),1)
                qsub.assert_not_called()
                f.write_bytes(b'GRIB')
            self.assertEqual(driver.main(['stats','write-job',str(p)]),0)
        manifests=sorted((self.root/'stats/comparison').glob('jobs/*/*/attempts/001/manifest.json'))
        self.assertEqual(len(manifests),3)
        self.assertEqual({(json.loads(m.read_text())['forecast_id'],json.loads(m.read_text())['fhr']) for m in manifests},
                         {('rrfs_ctl',6),('rrfs_ctl',12),('rrfs_expr',12)})
        self.assertTrue(all((m.parent/'run.pbs').is_file() for m in manifests))
        from types import SimpleNamespace
        from ush import job_control as jc
        from scripts.run_attempt import execute
        expt=self.root/'stats/comparison'
        raw['resources']={'memory':'2gb','walltime':'00:20:00','cpus':2,'threads':2}
        raw['scratch']={'root':'scratch'}
        self.write('stats.yaml',raw)
        with patch.object(driver,'field_check',return_value='present'), redirect_stdout(StringIO()):
            with patch('ush.reproducibility.revision',return_value='test-revision'), patch.object(jc.subprocess,'run',side_effect=[SimpleNamespace(returncode=0,stdout=f'{i}.server\n',stderr='') for i in (101,102,103)]) as qsub:
                self.assertEqual(driver.main(['stats','submit',str(p)]),0)
                self.assertEqual(qsub.call_count,3)
        attempt_files=sorted(expt.glob('jobs/*/*/attempts/002/attempt.json'))
        self.assertEqual(len(attempt_files),3)
        self.assertIn('ncpus=2:ompthreads=2:mem=2gb',(attempt_files[0].parent/'run.pbs').read_text())
        completed,failed,queued=[json.loads(f.read_text()) for f in attempt_files]
        def create_stat():
            path=Path(completed['scratch'])/'work/result.stat'
            path.write_text('VERSION MODEL\nrecord\n')
        with patch.dict(os.environ,{'PBS_JOBID':'101.server'}):
            execute(completed,callback=create_stat)
        with patch.dict(os.environ,{'PBS_JOBID':'102.server'}):
            with self.assertRaises(RuntimeError):
                execute(failed,callback=lambda:(_ for _ in ()).throw(RuntimeError('controlled test failure')))
        with patch.object(driver,'field_check',return_value='present'), redirect_stdout(StringIO()):
            with patch('ush.reproducibility.revision',return_value='test-revision'), patch.object(jc,'scheduler_state',return_value='queued'), patch.object(jc.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='104.server\n',stderr='')) as qsub:
                self.assertEqual(driver.main(['stats','submit',str(p),'--max-submit','1']),0)
                self.assertEqual(qsub.call_count,1)
        self.assertEqual(jc.status_record(Path(completed['jobs']))['attempt'],'002')
        self.assertEqual(jc.status_record(Path(failed['jobs']))['attempt'],'003')
        self.assertEqual(jc.status_record(Path(queued['jobs']))['attempt'],'002')


    def test_strict_prepared_and_forecast_only(self):
        raw=self.stats_config()
        raw.update(models={'rrfs':{}},selection={'domain':'ak','init_hours':[0],'forecast_hours':[12]},
                   observations={'mrms':{'use_prepared':True,'prepared_root':'prepared','raw_root':'raw'}},
                   input={'root':'ctl'},verification={'radar':{'mrms':{'variables':['REFC']}}})
        p=self.write('radar.yaml',raw)
        cfg,_=stats_resolve(p,raw,'plan')[0]
        apply_defaults(cfg,{})
        task=build_radar_task(cfg,'20261215',0,12,'/unused',('REFC',))
        folder=self.root/'raw/alaska/MergedReflectivityQCComposite'
        folder.mkdir(parents=True);(folder/'MergedReflectivityQCComposite_00.50_20261215-120000.grib2.gz').write_bytes(b'raw')
        resolve_task(task,cfg['observations'])
        self.assertIn('/prepared/',task['mrms_inputs'][0]['source'])
        self.assertNotIn('prepare',task['mrms_inputs'][0])
        native=deepcopy(raw);native.pop('verification');native.pop('observations')
        native['input']={'products':['surface']};native['archive']={'root':str(self.root/'cache'),'forecasts':True}
        self.assertTrue(stats_resolve(p,native,'fetch'))
        with self.assertRaisesRegex(ValueError,'forecast-only'):stats_resolve(p,native,'plan')


if __name__=='__main__':unittest.main()
