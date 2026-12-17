"""Local workflow tests. METplus is simulated, not a scientific reference."""
import datetime as dt
import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ush.stats.observation_prep import apply_defaults, nearest_radar, resolve_task
from ush.stats.radar_tasks import build_radar_task
from ush.stats.severe_tasks import build_severe_task, severe_request
from ush.stats.precip_tasks import stage_precip_task, mrms_relative
from ush.task_planner import requested_cases, check_forecast_paths
from scripts.stats.prepare_observations import prepare


def write(path, content=b'x'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


class DataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw = self.root / 'raw'
        self.prep = self.root / 'prepared'
        self.paths = dict(evs_prep_root=str(self.prep), raw_spc_root=str(self.raw),
                          raw_mrms_root=str(self.raw))
        self.cfg = dict(experiment=dict(name='test', domain='conus'),
                        model=dict(id='experimentA', verification_profile='rrfs'),
                        input=dict(root=str(self.root / 'fcst')),
                        output=dict(root=str(self.root / 'out')),
                        verification={'radar': {'mrms': {'variables': ['REFC']}}})
        self.product = 'MergedReflectivityQCComposite'

    def radar(self):
        apply_defaults(self.cfg, self.paths)
        return build_radar_task(self.cfg, '20261130', 12, 12, self.root, ['REFC'])

    def raw_file(self, stamp):
        return write(self.raw / 'conus' / self.product /
                     f'{self.product}_00.50_{stamp}.grib2.gz', gzip.compress(b'GRIB'))

    def run_prep(self, task, fake):
        for item in task['forecast_inputs']:
            write(Path(item['source']))
        for name in task['required_evs_files']:
            write(self.root / name)
        info = json.loads(stage_precip_task(task).read_text())
        with patch.dict(os.environ, VR_FIX_ROOT=str(self.root)), patch.object(
                subprocess, 'run', side_effect=fake) as call:
            prepare(info)
            self.assertEqual(call.call_count, 1)
        for item in info[info['obs_type'] + '_inputs']:
            self.assertTrue((Path(info[info['obs_type'] + '_stage_root']) / item['relative']).is_file())

    def test_midnight_tie_and_tolerance(self):
        valid = dt.datetime(2026, 12, 1)
        self.raw_file('20261130-234459')
        with self.assertRaisesRegex(ValueError, '15 minutes'):
            nearest_radar(self.raw, 'conus', 'REFC', valid)
        early = self.raw_file('20261130-234500')
        self.raw_file('20261201-001500')
        self.assertEqual(nearest_radar(self.raw, 'conus', 'REFC', valid), early)

    def test_raw_radar_and_mask_dates(self):
        self.cfg['observations'] = {'use_evs_prep': False}
        task = self.radar()
        write(self.prep / task['mrms_inputs'][0]['relative'])
        raw = self.raw_file('20261130-235900')
        resolve_task(task, self.cfg['observations'])
        self.assertEqual(task['mrms_inputs'][0]['source'], str(raw))
        self.assertEqual([i['date'] for i in task['outlooks']], ['20261130','20261129','20261128'])
        self.assertFalse(Path(task['run_dir']).exists())

        def fake(args, cwd, env, check):
            self.assertEqual(env['INITDATE'], '20261201')
            self.assertEqual(env['vhr'], '00')
            base = self.product + '_00.50_20261201-000000'
            self.assertEqual((Path(cwd)/'MRMS_conus_tmp'/(base+'.grib2')).read_bytes(), b'GRIB')
            write(Path(cwd)/'MRMS_conus'/(base+'.G227.nc'))
        self.run_prep(task, fake)

    def test_custom_prep_preferred(self):
        custom = self.root / 'alternate'
        self.cfg['observations'] = {'evs_prep_root': str(custom)}
        task = self.radar()
        path = write(custom / task['mrms_inputs'][0]['relative'])
        resolve_task(task, self.cfg['observations'])
        self.assertEqual(task['mrms_inputs'][0]['source'], str(path))
        self.assertNotIn('prepare', task['mrms_inputs'][0])

    def test_spc_pair_single_prep(self):
        self.cfg['verification'] = {'severe': {'spc': {'products': ['lsr','ppf']}}}
        apply_defaults(self.cfg, self.paths)
        task = build_severe_task(self.cfg, '20261130', 12, 24, self.root, ['lsr','ppf'])
        write(self.prep / task['spc_inputs'][0]['relative'])
        write(self.raw / '20261130/validation_data/weather/spc/spc_reports_20261130.csv',
              b'Time,Fscale\n1300,1\n')
        resolve_task(task, self.cfg['observations'])
        self.assertEqual(task['outlooks'][0]['date'], '20261130')

        def fake(args, cwd, env, check):
            self.assertEqual(env['REP_DATE'], '20261130')
            for product in ('lsr','ppf'):
                write(Path(cwd)/'point2grid'/f'spc.{product}.2026113012_2026120112.G211.nc')
        self.run_prep(task, fake)

    def test_forecast_only(self):
        self.cfg['verification'] = {'severe': {'prepare_only': True}}
        apply_defaults(self.cfg, {})
        request, = severe_request(self.cfg)
        task = build_severe_task(self.cfg, '20261130', 12, 24, self.root, *request)
        resolve_task(task, {})
        self.assertFalse(task['spc_inputs'])
        self.assertNotIn('outlooks', task)
        self.assertEqual(len(task['forecast_inputs']), 24)

    def test_schedule_and_aliases(self):
        ex = dict(init_date='20261130', cycles=[0,1], forecast_hours_by_cycle={0:[24],1:[3]})
        self.assertEqual(requested_cases(dict(experiment=ex)), [('20261130',0,24),('20261130',1,3)])
        task = self.radar()
        check_forecast_paths([task, task])
        with self.assertRaisesRegex(ValueError, 'maps to both'):
            check_forecast_paths([task, dict(task,cycle='06')])

    def test_domains(self):
        for nest, folder in [('hi','hawaii'), ('pr','carib')]:
            self.assertEqual(mrms_relative(dt.datetime(2026,12,1),3,'raw',nest),
                             folder+'/MultiSensorQPE/MRMS_MultiSensor_QPE_03H_Pass2_00.00_20261201-000000.grib2.gz')

    def test_unrelated_products(self):
        for family in ({'precip': {'ccpa': {}}}, {'snowfall': {}}):
            cfg = dict(verification=family)
            apply_defaults(cfg, self.paths)
            self.assertNotIn('observations', cfg)

    def test_outlook_issue_and_static_fallback(self):
        task = self.radar()
        write(self.prep / task['mrms_inputs'][0]['relative'])
        archive = write(self.raw / '20261130/validation_data/weather/spc/day1otlk_20261130_1200-shp.zip')
        write(self.prep / 'atmos.20261129/spc_otlk/spc_otlk.day2_1730_SLGT.v2026113012-2026120112.G227.nc')
        resolve_task(task, self.cfg['observations'])
        first, second, third = task['outlooks']
        self.assertEqual(first['archive'], str(archive))
        self.assertEqual(len(second['masks']), 1)
        self.assertFalse(third['masks'])
        self.assertNotIn('archive', third)

    def test_inventory(self):
        from ush.stats.evs_catalog import check_gridded_fields
        task = self.radar()
        write(Path(task['forecast_inputs'][0]['source']))
        cache = {}
        with patch('shutil.which', return_value='wgrib2'), patch.object(
                subprocess, 'run', return_value=subprocess.CompletedProcess(
                    [], 0, '1:0:d=20261201:REFC:entire atmosphere:', '')) as run:
            self.assertEqual(check_gridded_fields(task, cache), [])
            task['variables'] = ['RETOP']
            self.assertIn('RETOP', check_gridded_fields(task, cache)[0])
            self.assertEqual(run.call_count, 1)

    def test_cli_plan_scope(self):
        import sys
        repo = Path(__file__).resolve().parents[1]
        for args in (['plan','parm/examples/rrfs_precip_ccpa_smoke.yaml'],
                     ['plot','plan','parm/examples/plot_example12.yaml']):
            r = subprocess.run([sys.executable, 'drivers/driver.py'] + args, cwd=str(repo),
                               env=dict(os.environ, USER='test'), text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertIn('Plot request:' if args[0] == 'plot' else 'CCPA inputs', r.stdout)
            self.assertNotRegex(r.stdout, r'Traceback|METAR|PrepBUFR|SPC day|Raw [(]prepare')

    def test_empty_outlook(self):
        from scripts.stats.prepare_observations import empty_outlook
        archive = self.root / 'day2otlk_20261208_1730-shp.zip'
        for ext in ('dbf', 'shx', 'shp'):
            write(self.root / 'day2otlk' / ('day2otlk_20261208_1730_cat.' + ext))
        import struct
        dbf = self.root / 'day2otlk/day2otlk_20261208_1730_cat.dbf'

        def table(labels):
            fields = b''.join(struct.pack('<11sc4xB15x', name, b'C', 40)
                              for name in (b'LABEL2', b'LABEL'))
            rows = b''.join(b' ' + b'Other'.ljust(40) + v.ljust(40) for v in labels)
            return (struct.pack('<B3xIHH20x', 3, len(labels), 97, 81)
                    + fields + b'\r' + rows + b'\x1a')

        none = b'No Thunderstorms Forecast'
        for labels, expected in [([], True), ([none], True), ([none, b'SLGT'], False),
                                 ([b'TSTM'], False), ([b''], False)]:
            write(dbf, table(labels))
            self.assertEqual(empty_outlook(self.root, archive, 2), expected)
        for bad in (b'', table([none])[:-4], table([none]).replace(b'LABEL', b'OTHER')):
            write(dbf, bad)
            with self.assertRaises(RuntimeError):
                empty_outlook(self.root, archive, 2)
