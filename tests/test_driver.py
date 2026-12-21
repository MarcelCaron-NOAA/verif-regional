"""Run: python3 -m unittest discover -s tests -v"""
import datetime as dt
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / 'drivers' / 'driver.py'
spec = importlib.util.spec_from_file_location('driver', MODULE_PATH)
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


class DriverTest(unittest.TestCase):
    def test_grid2obs_plan_calls_global_show_plan(self):
        cfg = dict(experiment=dict(name='test', init_date='20240506', cycle=0, forecast_hour=9),
                   verification={'grid2obs':{'metar':['TMP2m']}},
                   machine={'profile':'machine.yaml'}, output={'root':'/unused'}, resources={'account':'TEST'})
        task = dict(init_date='20240506', cycle='00', fhr=9, forecast_inputs={},
                    forecast_id='rrfs', obs_type='metar', run_dir='/unused/test_2024050600_f009', evs_root='/unused/evs')
        with patch.object(driver, 'read_yaml', return_value=cfg), \
                patch.object(driver, 'resolve_verification', return_value=[(cfg,False)]), \
                patch.object(driver, 'apply_machine'), \
                patch.object(driver, 'apply_defaults'), \
                patch.object(driver, 'spec', return_value=task), \
                patch.object(driver, 'show_plan', return_value=[]) as plan:
            self.assertEqual(driver.main(['plan', 'test.yaml']), 0)
            plan.assert_called_once_with(task, check_field=False)

    def test_model_specific_pbs_display_names(self):
        task=dict(experiment='shun',forecast_id='rrfs_baseline',case='2024050800_f006_raob',
                  domain='conus',fhr=6)
        baseline=driver.job_name(task)
        getkf=driver.job_name(dict(task,forecast_id='rrfs_getkf'))
        self.assertTrue(baseline.startswith('vr_basf006_'))
        self.assertTrue(getkf.startswith('vr_getf006_'))
        self.assertNotEqual(baseline,getkf)
        self.assertLessEqual(len(baseline),15)
        self.assertNotEqual(baseline,driver.job_name(dict(task,case='2024050900_f006_raob')))

    def test_fetch_preview_option(self):
        with patch.object(driver,'read_yaml',return_value={}), \
                patch.object(driver,'execute_requests',return_value=0) as execute:
            self.assertEqual(driver.main(['stats','fetch','x.yaml','--preview']),0)
            self.assertTrue(execute.call_args[0][0].preview)
            self.assertEqual(driver.main(['stats','fetch','x.yaml']),0)
            self.assertFalse(execute.call_args[0][0].preview)

    def test_compact_pressure_inventory_diagnostic(self):
        result=driver.check_field('unused',{'definition':{
            'var1_fcst_name':'TMP','var1_fcst_levels':"'P1000, P925, P850, P500'"}})
        self.assertEqual(result,'not checked (multi-level selection: 4 pressure levels)')

    def test_date_math(self):
        initial, valid, lead = driver.time_case(dict(
            model='rrfs', domain='conus', verification='grid2obs_metar_tmp2m',
            init_date='20261115', cycle=0, forecast_hour=6))
        self.assertEqual((initial.strftime('%Y%m%d%H'), valid.strftime('%Y%m%d%H'), lead),
                         ('2026111500', '2026111506', 6))

    def test_cross_midnight(self):
        initial, valid, lead = driver.time_case(dict(
            model='rrfs', domain='conus', verification='grid2obs_metar_tmp2m',
            init_date='20261114', cycle=18, forecast_hour=12))
        self.assertEqual(valid.strftime('%Y%m%d%H'), '2026111506')

    def test_symlinks_and_protection(self):
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            src = d / 'original.grib2'
            src.write_bytes(b'GRIBexample')
            target = d / 'input/rrfs.20261115/00/rrfs.t00z.2dfld.3km.f006.conus.grib2'
            driver.symlink_checked(src, target)
            self.assertTrue(target.is_symlink())
            self.assertEqual(target.read_bytes(), b'GRIBexample')
            driver.symlink_checked(src, target)
            other = d / 'different.grib2'
            other.touch()
            with self.assertRaises(RuntimeError):
                driver.symlink_checked(other, target)

    def test_source_template(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = {'input': {'root': folder, 'template': 'archive/{init_date}/{cycle}/f{fhr:03d}.grib2'}}
            init = dt.datetime(2026, 11, 15, 0)
            valid = dt.datetime(2026, 11, 15, 6)
            source, rel = driver.source_paths(cfg, init, valid, 6)
            self.assertEqual(source, Path(folder) / 'archive/20261115/00/f006.grib2')
            self.assertEqual(str(rel), 'rrfs.20261115/00/rrfs.t00z.2dfld.3km.f006.conus.grib2')


if __name__ == '__main__':
    unittest.main()

