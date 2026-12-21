import json
import tempfile
import unittest
from pathlib import Path

from ush.stats.snowfall_tasks import build_snowfall_task, snowfall_request, stage_snowfall_task, CATALOG


class SnowfallTaskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        catalog = self.root / CATALOG
        catalog.parent.mkdir(parents=True)
        catalog.write_text('generate_stats_jobs_dict = ' + repr({
            var: {'nohrsc': {model: {} for model in ('rrfs', 'hrrr', 'rrfsmem')}}
            for var in ('WEASD', 'SNOD', 'ASNOW')
        }))
        self.cfg = {
            'experiment': {'name': 'test', 'domain': 'conus'},
            'model': {'id': 'experiment_model', 'verification_profile': 'rrfs'},
            'input': {'root': str(self.root / 'forecast')},
            'observations': {'nohrsc_root': str(self.root / 'obs')},
            'output': {'root': str(self.root / 'out')},
            'verification': {'snowfall': {'nohrsc': {'variables': ['WEASD', 'SNOD', 'ASNOW'],
                'accumulations': [6, 24], 'statistics': ['categorical', 'neighborhood']}}},
        }

    def test_profiles_accumulations_and_staging(self):
        for profile in ('rrfs', 'hrrr', 'rrfsmem'):
            self.cfg['model']['verification_profile'] = profile
            if profile == 'rrfsmem':
                self.cfg['model']['member'] = 1
            for acc, stat in snowfall_request(self.cfg):
                task = build_snowfall_task(self.cfg, '20261126', 12, 24, self.root, acc, stat)
                self.assertEqual([f['lead'] for f in task['forecast_inputs']], [24-acc, 24])
                self.assertEqual(task['nohrsc_inputs'][0]['relative'],
                    f'20261127/wgrbbul/nohrsc_snowfall/sfav2_CONUS_{acc}h_2026112712_grid184.grb2')
                self.assertEqual(task['variables'], ['WEASD', 'SNOD', 'ASNOW'])
                self.assertEqual(task['forecast_id'], 'experiment_model')
                if profile == 'rrfsmem':
                    self.assertIn('/m001/', task['forecast_inputs'][0]['relative'])
        # Test the existing shared staging contract, including manifest identity.
        for item in task['forecast_inputs'] + task['nohrsc_inputs']:
            path = Path(item['source'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'GRIB')
        for item in task['required_evs_files']:
            path = self.root / item
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_text('test')
        manifest = json.loads(stage_snowfall_task(task).read_text())
        self.assertEqual(manifest['obs_acc'], 24)
        self.assertTrue((Path(manifest['nohrsc_stage_root']) / task['nohrsc_inputs'][0]['relative']).is_symlink())
        self.assertEqual(json.loads(stage_snowfall_task(task).read_text()), manifest)

    def test_invalid_valid_hour_and_variable(self):
        with self.assertRaisesRegex(ValueError, '12Z'):
            build_snowfall_task(self.cfg, '20261126', 0, 24, self.root, 24, 'categorical')
        with self.assertRaisesRegex(ValueError, 'shorter'):
            build_snowfall_task(self.cfg, '20261126', 0, 3, self.root, 6, 'categorical')
        self.cfg['verification']['snowfall']['nohrsc']['variables'] = ['INVALID']
        with self.assertRaisesRegex(ValueError, 'Unsupported EVS snowfall variable'):
            build_snowfall_task(self.cfg, '20261126', 12, 24, self.root, 6, 'categorical')
