"""Offline dependency, staging and EVS checkout compatibility checks."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO
import json

from drivers import driver
from ush.stats.evs_dependencies import (environment_issues, evs_revision,
                                        missing_dependencies, provenance,
                                        verify_staged_dependencies, wcoss2_dependencies)
from ush.stats.precip_tasks import build_precip_task, stage_precip_task
from ush.stats.radar_tasks import build_radar_task
from ush.stats.severe_tasks import build_severe_task
from ush.stats.snowfall_tasks import build_snowfall_task


class DependencyTests(unittest.TestCase):
    def test_revision_is_not_inherited_from_parent_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'extracted').mkdir()
            subprocess.run(['git','init','-q',str(root)], check=True)
            subprocess.run(['git','-C',str(root),'-c','user.name=Test',
                            '-c','user.email=test@example.invalid',
                            'commit','--allow-empty','-qm','fixture'], check=True)
            self.assertIsNotNone(evs_revision(root))
            self.assertIsNone(evs_revision(root / 'extracted'))

    def test_missing_or_modified_evs_and_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root / 'versions/run.ver'
            file.parent.mkdir()
            file.write_text('export met_ver=12.0.1\nexport metplus_ver=6.0.0\n')
            task = dict(evs_root=str(root), required_evs_files=['versions/run.ver','a.conf'])
            self.assertEqual(missing_dependencies(task), ['a.conf'])
            (root/'a.conf').write_text('original')
            task.update(provenance(task))
            self.assertEqual(task['evs_declared_versions']['met_ver'], '12.0.1')
            verify_staged_dependencies(task)
            (root/'a.conf').write_text('modified')
            with self.assertRaisesRegex(RuntimeError, 'EVS changed after staging: a.conf'):
                verify_staged_dependencies(task)
            (root/'a.conf').unlink()
            self.assertEqual(missing_dependencies(task), ['a.conf'])
            with self.assertRaisesRegex(RuntimeError, 'a.conf'):
                verify_staged_dependencies(task)

    def test_environment_checks_are_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task = dict(env_setup=str(root/'env.sh'), fix_root=str(root/'fix'))
            self.assertEqual(len(environment_issues(task)), 2)
            (root/'env.sh').touch()
            (root/'fix').mkdir()
            self.assertEqual(len(environment_issues(task)), 1)
            task.update(verification_case='severe', severe_products=[])
            self.assertEqual(environment_issues(task), [])
            self.assertEqual(wcoss2_dependencies('wcoss2_env.sh','plots'),
                             ['versions/run.ver','dev/modulefiles/cam/cam_plots.sh'])
            self.assertEqual(wcoss2_dependencies('site.sh'), [])


class PinnedSourceTests(unittest.TestCase):
    def test_planner_dependencies_and_paths_for_supported_families(self):
        evs = Path(os.environ.get('VERIF_REGIONAL_EVS_ROOT',
                                  str(driver.REPO/'evs'))).resolve()
        if not (evs/'ush/cam').is_dir():
            self.skipTest('Initialize EVS submodule or set VERIF_REGIONAL_EVS_ROOT')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            setup = root/'wcoss2_env.sh'
            setup.touch()
            (root/'fix/masks').mkdir(parents=True)
            machine = dict(environment=dict(setup_script=str(setup),fix_root=str(root/'fix')))
            for profile in ('rrfs','rrfsmem','hrrr'):
                cfg = dict(experiment=dict(name='check',domain='conus',init_date='20261215',
                                           cycle=0,forecast_hour=12),
                           model=dict(id=profile,verification_profile=profile),
                           input=dict(root=str(root/'forecast')),
                           observations=dict(root=str(root/'obs'),ccpa_root=str(root/'obs'),
                                             mrms_root=str(root/'obs'),nohrsc_root=str(root/'obs'),
                                             spc_root=str(root/'obs')),
                           output=dict(root=str(root/'out')))
                if profile=='rrfsmem': cfg['model']['member']=1
                for obs,variables in [('metar',['TMP2m','PTYPE','CEILING']),
                                      ('raob',['TMP','HGT','SBCAPE'])]:
                    # Only request actual catalog variables for this profile.
                    available=driver.discover(evs,profile,obs)
                    selected=[v for v in variables if v in available and
                              available[v]['status']!='needs-adapter']
                    self.assertTrue(selected)
                    cfg['verification']={'grid2obs':{obs:selected}}
                    task=driver.spec(root/'request.yaml',str(evs),context={
                        'cfg':cfg,'machine':machine,'machine_cfg':root/'machine.yaml'})
                    self.assertEqual(task['missing_evs'], [], (profile, obs))
                    self.assertEqual(len(task['forecast_inputs']),len(set(task['variable_sets'].values())))
                    self.assertIn('ush/cam/cam_util.py',task['required_evs_files'])
                    self.assertIn('versions/run.ver',task['required_evs_files'])
                    if obs=='raob':
                        self.assertFalse(any('obsMETAR' in f for f in task['required_evs_files']))
                        if profile in ('rrfs','rrfsmem') and 'SBCAPE' in selected:
                            self.assertEqual(set(task['forecast_inputs']), {'0','1'})
                    for item in task['forecast_inputs'].values():
                        source = Path(item['source'])
                        source.parent.mkdir(parents=True,exist_ok=True)
                        source.write_bytes(b'GRIB')
                    obs_file = Path(task['obs_file'])
                    obs_file.parent.mkdir(parents=True,exist_ok=True)
                    obs_file.write_bytes(b'BUFR')
                    # Separate the test cases by profile; actual managed
                    # scratch paths already distinguish model and case.
                    task['run_dir'] = str(root/'staging'/profile/obs)
                    with patch.object(driver,'field_check',return_value='present'), redirect_stdout(StringIO()):
                        result = json.loads(driver.stage(task).read_text())
                    for set_num,item in task['forecast_inputs'].items():
                        link=Path(result['forecast_staged_by_set'][set_num])
                        self.assertTrue(link.is_symlink())
                        self.assertEqual(link.resolve(),Path(item['source']).resolve())
                    self.assertEqual(Path(result['obs_staged']).resolve(),obs_file.resolve())
                cfg['verification']={'precip':{'ccpa':{'accumulations':[24],
                                                       'statistics':['categorical']}}}
                task=build_precip_task(cfg,'20261214',12,24,evs,24,'categorical')
                self.assertEqual(len(task['forecast_inputs']),24)
                self.assertEqual([x['lead'] for x in task['forecast_inputs']],list(range(1,25)))
                self.assertEqual(missing_dependencies(task),[])
                for item in task['forecast_inputs'] + task['ccpa_inputs']:
                    source=Path(item['source'])
                    source.parent.mkdir(parents=True,exist_ok=True)
                    source.write_bytes(b'GRIB')
                task['run_dir']=str(root/'staging'/profile/'precip_24h')
                with redirect_stdout(StringIO()):
                    result=json.loads(stage_precip_task(task).read_text())
                for item in task['forecast_inputs']:
                    link=Path(result['forecast_stage_root'])/item['relative']
                    self.assertTrue(link.is_symlink())
                    self.assertEqual(link.resolve(),Path(item['source']).resolve())
                # Three-hour regional MRMS accumulation paths.
                for domain in (('ak',) if profile=='hrrr' else ('ak','hi','pr')):
                    cfg['experiment']['domain']=domain
                    cfg['verification']={'precip':{'mrms':{'accumulations':[3],
                                                           'statistics':['neighborhood']}}}
                    task=build_precip_task(cfg,'20261215',0,12,evs,3,'neighborhood')
                    self.assertEqual(missing_dependencies(task),[])
                    self.assertEqual(len(task['forecast_inputs']),3)
                    self.assertTrue(all(f['relative'].endswith(f'.{domain}.grib2')
                                        for f in task['forecast_inputs']))
                cfg['experiment']['domain']='conus'
                cfg['verification']={'radar':{'mrms':{'variables':['REFC','RETOP']}}}
                task=build_radar_task(cfg,'20261215',0,12,evs,('REFC','RETOP'))
                self.assertEqual(missing_dependencies(task),[])
                cfg['verification']={'severe':{'spc':{'products':['lsr','ppf']}}}
                task=build_severe_task(cfg,'20261214',12,24,evs,('lsr','ppf'))
                self.assertEqual(missing_dependencies(task),[])
                self.assertEqual(len(task['forecast_inputs']),24)
                cfg['verification']={'snowfall':{'nohrsc':{'variables':['ASNOW'],
                                      'accumulations':[6],'statistics':['categorical']}}}
                task=build_snowfall_task(cfg,'20261215',0,12,evs,6,'categorical')
                self.assertEqual(missing_dependencies(task),[])
                self.assertEqual([x['lead'] for x in task['forecast_inputs']],[6,12])
