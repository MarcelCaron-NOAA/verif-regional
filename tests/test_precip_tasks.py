"""Focused planner tests; no operational data or MET runtime required."""
import datetime as dt
from pathlib import Path
import tempfile
import unittest

from ush.precip_tasks import (
    build_precip_task, ccpa_relative, precip_request, resolve_ccpa,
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
