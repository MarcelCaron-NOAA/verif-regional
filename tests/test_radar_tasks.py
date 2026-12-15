"""Radar planning/staging and runner contract (no WCOSS2 or MET required)."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from ush.stats.radar_tasks import build_radar_task, radar_request, show_radar_plan, stage_radar_task
from ush.task_state import ensure_safe_run


class RadarTaskTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = {
            'experiment': {'name': 'test', 'domain': 'conus'},
            'model': {'id': 'my_model', 'verification_profile': 'rrfs'},
            'input': {'root': str(self.root / 'fcst')},
            'observations': {'mrms_root': str(self.root / 'obs')},
            'output': {'root': str(self.root / 'out')},
            'verification': {'radar': {'mrms': {'variables': ['REFC', 'RETOP']}}},
        }

    def task(self):
        request, = radar_request(self.cfg)
        task = build_radar_task(self.cfg, '20261130', 18, 12, self.root, *request)
        task['fix_root'] = str(self.root / 'fix')
        return task

    def test_profiles_domains_and_valid_date(self):
        for domain in ('conus', 'ak'):
            self.cfg['experiment']['domain'] = domain
            variables = ['REFC', 'RETOP'] if domain == 'conus' else ['REFC']
            self.cfg['verification']['radar']['mrms']['variables'] = variables
            for profile in ('rrfs', 'hrrr', 'rrfsmem'):
                self.cfg['model'] = {'id': 'my_model', 'verification_profile': profile}
                if profile == 'rrfsmem':
                    self.cfg['model']['member'] = 2
                task = self.task()
                self.assertEqual(task['vdate'], '20261201')
                self.assertEqual(task['vhour'], '06')
                self.assertEqual(task['forecast_id'], 'my_model')
                self.assertEqual(task['variables'], variables)
                forecast = task['forecast_inputs'][0]['relative']
                self.assertIn('wrfprsf12' if profile == 'hrrr' else '2dfld.3km.f012', forecast)
                if profile == 'rrfsmem':
                    self.assertIn('/m002/', forecast)
                if domain == 'ak':
                    self.assertTrue(forecast.endswith('.ak.grib2'))
                grid, directory = ('G227', 'conus') if domain == 'conus' else ('G091', 'alaska')
                self.assertEqual(task['mrms_inputs'][0]['relative'],
                    f'atmos.20261201/mrms/{directory}/MergedReflectivityQCComposite_00.50_20261201-060000.{grid}.nc')
                if domain == 'conus':
                    self.assertIn('EchoTop18_00.50_', task['mrms_inputs'][1]['relative'])

    def test_request_validation(self):
        self.cfg['experiment']['domain'] = 'ak'
        with self.assertRaisesRegex(ValueError, 'only REFC'):
            self.task()
        self.cfg['verification']['radar']['mrms']['variables'] = ['REFC', 'REFC']
        with self.assertRaises(ValueError):
            self.task()

    def test_stage_and_mock_runner(self):
        task = self.task()
        def create(path, content='fixture'):
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        for item in task['forecast_inputs'] + task['mrms_inputs']:
            create(item['source'])
        for item in task['required_evs_files']:
            create(self.root / item)
        mask = self.root / 'fix/masks/Bukovsky_G227_CONUS.nc'
        for region in ('CONUS', 'CONUS_East', 'CONUS_West', 'CONUS_Central', 'CONUS_South'):
            create(self.root / f'fix/masks/Bukovsky_G227_{region}.nc')
        create(self.root / 'ush/cam/evs_cam_stats_check_otlk.py',
               'import os\nfrom pathlib import Path\n'
               'assert os.environ["VDATE"] == "20261201"\n'
               f'Path(os.environ["DATA"], "mask_list").write_text({str(mask)!r})\n')
        self.assertEqual(show_radar_plan(task), [])
        manifest = stage_radar_task(task)
        info = json.loads(manifest.read_text())
        ensure_safe_run(task)
        self.assertTrue((Path(info['mrms_stage_root']) / task['mrms_inputs'][0]['relative']).is_symlink())
        fake = self.root / 'bin/run_metplus.py'
        create(fake, '''#!/usr/bin/env bash
set -eu
[[ "$MODEL" == my_model && "$VDATE" == 20261201 && "$vhr" == 06 && "$fhrs" == 12 ]]
[[ "$VERIF_GRID" == G227 && "$NBR_WIDTH" == 17 ]]
[[ -s "$MODEL_INPUT_DIR/$MODEL_INPUT_TEMPLATE" && -s "$EVSINmrms/$OBS_INPUT_TEMPLATE" ]]
[[ "$RADAR_FIELD" == REFC || "$RADAR_FIELD" == RETOP ]]
[[ "$4" == *"GridStat_fcstCAM_obsMRMS_${RADAR_FIELD}.conf" ]]
printf 'VERSION HEADER\\nV12.0.1 fixture\\n' > "$DATA/workdirs/job$JOBNUM/grid_stat/test.stat"
''')
        fake.chmod(0o755)
        env = dict(os.environ, PATH=str(fake.parent) + os.pathsep + os.environ['PATH'],
                   MET_ROOT=str(self.root), METPLUS_PATH=str(self.root),
                   VR_FIX_ROOT=task['fix_root'], VR_ENV_SETUP='')
        runner = Path(__file__).resolve().parents[1] / 'scripts/stats/run_radar.sh'
        result = subprocess.run(['bash', str(runner), str(manifest)], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('STAT files: 2', result.stdout)
        self.assertEqual(len(list(Path(task['run_dir']).rglob('*.stat'))), 2)
