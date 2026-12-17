"""Focused planner tests; no operational data or MET runtime required."""
import datetime as dt
from pathlib import Path
import tempfile
import unittest

from ush.stats.precip_tasks import (
    build_precip_task, ccpa_relative, precip_request, resolve_ccpa,
    mrms_relative, stage_precip_task,
)


class PrecipTaskTest(unittest.TestCase):
    def test_ccpa_24h_hierarchy(self):
        valid = dt.datetime(2026, 11, 24, 12)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def create(bucket, offsets):
                for offset in offsets:
                    end = valid - dt.timedelta(hours=offset)
                    file = root / ccpa_relative(end, bucket)
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(b'GRIB')

            create(1, range(24))
            create(3, range(0, 21, 3))  # Missing one 3h component.
            self.assertEqual(resolve_ccpa(root, valid, 24)[0], 1)
            create(3, [21])
            bucket, files = resolve_ccpa(root, valid, 24)
            self.assertEqual((bucket, len(files)), (3, 8))
            self.assertEqual(files[0][1], valid - dt.timedelta(hours=21))
            self.assertEqual(files[-1][1], valid)
            create(24, [0])
            self.assertEqual(resolve_ccpa(root, valid, 24)[0], 24)
            self.assertEqual(resolve_ccpa(root, valid, 24, '3hourly')[0], 3)
            self.assertEqual(resolve_ccpa(root, valid, 24, 'hourly')[0], 1)

    def test_ccpa_midnight(self):
        self.assertEqual(
            ccpa_relative(dt.datetime(2026, 11, 23, 21), 3),
            'ccpa.20261124/00/ccpa.t21z.03h.hrap.conus.gb2',
        )

    def test_all_profiles_and_accumulations(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = {
                'experiment': {'name': 'test', 'domain': 'conus'},
                'input': {'root': folder},
                'observations': {'ccpa_root': folder, 'ccpa_source': 'hourly'},
                'output': {'root': folder},
                'verification': {'precip': {'ccpa': {
                    'accumulations': [1, 3, 24],
                    'statistics': ['categorical', 'neighborhood'],
                }}},
            }
            self.assertEqual(len(precip_request(cfg)), 6)
            for profile in ('rrfs', 'hrrr', 'rrfsmem'):
                cfg['model'] = {'id': 'experiment_model',
                                'verification_profile': profile}
                if profile == 'rrfsmem':
                    cfg['model']['member'] = 2
                for acc, statistic in precip_request(cfg):
                    task = build_precip_task(cfg, '20261123', 12, 24,
                                             folder, acc, statistic)
                    self.assertEqual(len(task['forecast_inputs']), acc)
                    self.assertEqual(len(task['ccpa_inputs']), acc)
                    self.assertEqual(task['forecast_inputs'][0]['lead'], 25-acc)
                    self.assertEqual(task['forecast_inputs'][-1]['lead'], 24)
                    self.assertEqual(task['forecast_id'], 'experiment_model')
                    self.assertEqual(task['vdate'], '20261124')
                    self.assertTrue(task['run_dir'].endswith(f'{acc:02d}h_{statistic}'))
                    self.assertTrue(task['required_evs_files'][0].endswith(profile))
                    rel = task['forecast_inputs'][-1]['relative']
                    if profile == 'rrfsmem':
                        self.assertIn('/m002/rrfs.t12z.m002.', rel)
                    elif profile == 'hrrr':
                        self.assertIn('hrrr.t12z.wrfsfcf24.grib2', rel)
                    else:
                        self.assertIn('rrfs.t12z.2dfld.3km.f024.', rel)

    def test_valid_hour_constraints(self):
        cfg = {
            'experiment': {'name': 'test', 'domain': 'conus'},
            'model': {'id': 'rrfs', 'verification_profile': 'rrfs'},
            'input': {'root': '/tmp'}, 'observations': {'ccpa_root': '/tmp'},
            'output': {'root': '/tmp'},
        }
        with self.assertRaisesRegex(ValueError, '12Z'):
            build_precip_task(cfg, '20261123', 0, 24, '/tmp', 24, 'categorical')
        with self.assertRaisesRegex(ValueError, '3-hourly'):
            build_precip_task(cfg, '20261123', 0, 4, '/tmp', 3, 'categorical')
        task = build_precip_task(cfg, '20261123', 0, 4, '/tmp', 1, 'categorical')
        self.assertEqual(task['vhour'], '04')

    def test_mrms_alaska_staging_and_fallback(self):
        valid = dt.datetime(2026, 11, 27, 12)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cfg = {
                'experiment': {'name': 'ak_test', 'domain': 'ak'},
                'model': {'id': 'hrrr', 'verification_profile': 'hrrr'},
                'input': {'root': str(root / 'forecast')},
                'observations': {'mrms_root': str(root / 'obs')},
                'output': {'root': str(root / 'output')},
                'verification': {'precip': {'mrms': {
                    'accumulations': [3],
                    'statistics': ['categorical', 'neighborhood'],
                }}},
            }
            for offset in range(3):
                end = valid - dt.timedelta(hours=offset)
                path = root / 'obs' / mrms_relative(end, 1)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'GRIB')
            task = build_precip_task(cfg, '20261126', 12, 24, root, 3, 'categorical')
            self.assertEqual(task['obs_acc'], 1)
            self.assertEqual(len(task['mrms_inputs']), 3)
            self.assertEqual(task['forecast_inputs'][-1]['relative'],
                             'hrrr.20261126/alaska/hrrr.t12z.wrfsfcf24.ak.grib2')
            self.assertIn('PCPCombine_obsMRMS.conf', ' '.join(task['required_evs_files']))
            self.assertTrue(task['run_dir'].endswith('precip_mrms_03h_categorical'))
            for item in task['forecast_inputs']:
                path = Path(item['source'])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'GRIB')
            for item in task['required_evs_files']:
                path = root / item
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('test')
            manifest = stage_precip_task(task)
            self.assertTrue(manifest.is_file())
            self.assertTrue((Path(task['run_dir']) / 'input/mrms' /
                             task['mrms_inputs'][0]['relative']).is_symlink())
            cfg['model'] = {'id': 'rrfsmem1', 'verification_profile': 'rrfsmem', 'member': 1}
            task = build_precip_task(cfg, '20261126', 12, 24, root, 3, 'neighborhood')
            self.assertIn('/m001/rrfs.t12z.m001.', task['forecast_inputs'][-1]['relative'])
            self.assertTrue(task['forecast_inputs'][-1]['relative'].endswith('.ak.grib2'))
            cfg['observations']['mrms_layout'] = 'raw'
            cfg['observations']['mrms_source'] = 'direct'
            task = build_precip_task(cfg, '20261126', 12, 24, root, 3, 'neighborhood')
            self.assertTrue(task['mrms_inputs'][0]['source'].endswith(
                'alaska/MultiSensorQPE/MultiSensor_QPE_03H_Pass2_00.00_20261127-120000.grib2.gz'))
            self.assertEqual(task['mrms_inputs'][0]['relative'],
                             'atmos.20261127/mrms/mrms.t12z.03h.ak.gb2.gz')
            cfg['model'] = {'id': 'rrfs', 'verification_profile': 'rrfs'}
            for nest in ('ak', 'hi', 'pr'):
                cfg['experiment']['domain'] = nest
                task = build_precip_task(cfg, '20261126', 12, 24, root, 3, 'categorical')
                resolution = '3km' if nest == 'ak' else '2p5km'
                self.assertIn(f'.{resolution}.f024.{nest}.grib2', task['forecast_inputs'][-1]['relative'])
                self.assertTrue(task['mrms_inputs'][0]['relative'].endswith(f'.{nest}.gb2.gz'))
