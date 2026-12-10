"""Severe planning, staging and mocked METplus runner contract."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from ush.stats.severe_tasks import build_severe_task, severe_request, show_severe_plan, stage_severe_task
from ush.task_state import ensure_safe_run


class SevereTaskTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = dict(experiment=dict(name='test', domain='conus'),
                        model=dict(id='custom', verification_profile='rrfs'),
                        input=dict(root=str(self.root / 'fcst')),
                        observations=dict(spc_root=str(self.root / 'obs')),
                        output=dict(root=str(self.root / 'out')),
                        verification=dict(severe=dict(spc=dict(products=['lsr', 'ppf']))))

    def task(self, cycle=12, lead=24):
        request, = severe_request(self.cfg)
        result = build_severe_task(self.cfg, '20261124', cycle, lead, self.root, *request)
        result['fix_root'] = str(self.root / 'fix')
        return result

    def create(self, path, content='fixture'):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def test_windows_profiles_and_prepared_paths(self):
        for profile in ('rrfs', 'hrrr', 'rrfsmem'):
            self.cfg['model'] = dict(id='custom', verification_profile=profile)
            if profile == 'rrfsmem':
                self.cfg['model']['member'] = 2
            self.cfg['input'].pop('severe_source', None)
            task = self.task(0, 36)
            self.assertEqual(task['accum_begin'], '2026112412')
            self.assertEqual(task['accum_end'], '2026112512')
            self.assertEqual([f['lead'] for f in task['forecast_inputs']], list(range(13, 37)))
            self.assertEqual(task['spc_inputs'][0]['relative'], 'atmos.20261124/spc_lsr/spc.lsr.2026112412_2026112512.G211.nc')
            self.assertEqual(task['forecast_id'], 'custom')
            self.assertIn('wrfprsf13' if profile == 'hrrr' else '2dfld.3km.f013', task['forecast_inputs'][0]['relative'])
            if profile == 'rrfsmem':
                self.assertIn('/m002/', task['severe_met_template'])
            self.cfg['input']['severe_source'] = 'prepared'
            task = self.task()
            name = {'rrfs': 'rrfs.m000ctl', 'hrrr': 'hrrr', 'rrfsmem': 'rrfsmem2.m0002'}[profile]
            self.assertEqual(len(task['forecast_inputs']), 1)
            self.assertTrue(task['forecast_inputs'][0]['relative'].endswith(f'{name}.t12z.MXUPHL25_A24.SSPF.2026112412-2026112512.f24.nc'))

    def test_validation(self):
        for cycle, lead in ((12, 12), (12, 25), (3, 33)):
            with self.assertRaises(ValueError):
                self.task(cycle, lead)
        self.cfg['verification']['severe']['spc']['products'] = ['lsr', 'lsr']
        with self.assertRaises(ValueError):
            self.task()

    def test_mock_runner_raw_and_prepared(self):
        fake = self.root / 'bin/run_metplus.py'
        self.create(fake, '''#!/usr/bin/env bash
set -eu
[[ "$MODELNAME" == custom && "$VDATE" == 20261125 && "$VERIF_GRID" == G211 ]]
if [[ "$STEP" == prep ]]; then
    [[ "$VR_SOURCE" == raw && "$MXUPHL25_THRESH1" == 75.0 && "$GAUSS_RAD" == 120 ]]
    [[ "$4" == *GenEnsProd_fcstRRFS_MXUPHL_SurrogateSevere.conf ]]
    [[ "$MEMNUM" == ctl && "$fhr_end" == 24 && "$vhr" == 12 ]]
    out="$DATA/sspf/rrfs.20261124/custom.m000ctl.t12z.MXUPHL25_A24.SSPF.2026112412-2026112512.f24.nc"
    mkdir -p "$(dirname "$out")"; echo mock > "$out"
else
    [[ -s "$EVSINfcst/$MODEL_INPUT_TEMPLATE" && "$fhrs" == 24 ]]
    [[ "$ADD_CONUS_REGIONS" == False && "$ADD_CONUS_SUBREGIONS" == False ]]
    if [[ "$4" == *obsLSR.conf ]]; then
        [[ -s "$EVSINspclsr/$obs_lsr_file" ]]
    else
        [[ "$4" == *obsPPF.conf && -s "$EVSINspclsr/$obs_ppf_file" ]]
    fi
    mkdir -p "$DATA/grid_stat"
    printf 'VERSION HEADER\\nV12.0.1 fixture\\n' > "$DATA/grid_stat/test.stat"
fi
''')
        fake.chmod(0o755)
        mask = self.root / 'fix/masks/Bukovsky_G211_CONUS.nc'
        self.create(mask)
        for mode in ('raw', 'prepared'):
            self.cfg['input']['severe_source'] = mode
            self.cfg['experiment']['name'] = mode
            task = self.task()
            for item in task['forecast_inputs'] + task['spc_inputs']:
                self.create(item['source'])
            for item in task['required_evs_files']:
                self.create(self.root / item)
            self.create(self.root / 'ush/cam/evs_cam_stats_check_otlk.py',
                        'import os\nfrom pathlib import Path\n'
                        'assert os.environ["VDATE"] == "20261125"\n'
                        f'Path(os.environ["DATA"], "mask_list").write_text({str(mask)!r})\n')
            self.assertEqual(show_severe_plan(task), [])
            manifest = stage_severe_task(task)
            ensure_safe_run(task)
            self.assertEqual(json.loads(manifest.read_text())['severe_source'], mode)
            env = dict(os.environ, PATH=str(fake.parent) + os.pathsep + os.environ['PATH'],
                       MET_ROOT=str(self.root), METPLUS_PATH=str(self.root),
                       VR_FIX_ROOT=task['fix_root'], VR_ENV_SETUP='')
            runner = Path(__file__).resolve().parents[1] / 'scripts/stats/run_severe.sh'
            result = subprocess.run(['bash', str(runner), str(manifest)], env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('STAT files: 2', result.stdout)
            self.assertEqual(len(list(Path(task['run_dir']).rglob('*.stat'))), 2)
