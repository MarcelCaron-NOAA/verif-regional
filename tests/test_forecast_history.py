"""Local regression for operational archive identity and exact product matching."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from ush.stats.forecast_history import (forecast_defaults, forecast_location,
                                        forecast_requirements, native_requirements)
from ush.stats.hpss import Inventory, member_index, retrieve
from test_history import GRIB, inventory_text


class ForecastHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = dict(archive=dict(root=str(self.root), forecasts=True),
                        experiment=dict(name='test', domain='conus', init_date='20261126',
                                        cycle=0, forecast_hour=3),
                        model=dict(verification_profile='rrfsmem', id='rrfsmem1', member=1),
                        input=dict(root='archive'))
        self.machine = dict(paths=dict(forecast_roots={'rrfsmem': '/ops/rrfs'}))
        self.rel = 'rrfsens.20261126/00/m001/rrfs.t00z.m001.2dfld.3km.f003.conus.grib2'

    def test_exact_forecast_locations(self):
        self.assertEqual(forecast_location('forecasts/' + self.rel),
                         ('5year', '20261126', 'com_rrfs_VERSION_rrfs.2026112600.m001.2dfld.conus.tar', './' + self.rel))
        self.assertEqual(forecast_location('forecasts/hrrr.20261209/conus/hrrr.t03z.wrfprsf01.grib2'),
                         ('standard', '20261209', 'com_hrrr_VERSION_hrrr.20261209_conus00-05.wrf.tar', './hrrr.t03z.wrfprsf01.grib2'))
        self.assertEqual(forecast_location('forecasts/rap.20261209/rap.t03z.awip32f03.grib2'),
                         ('2year', '20261209', 'com_rap_VERSION_rap.2026120900-05.awip32.tar', './rap.t03z.awip32f03.grib2'))
        self.assertEqual(forecast_location('forecasts/rrfs.20261126/01/rrfs.t01z.2dfld.3km.f000.na.grib2')[2],
                         'com_rrfs_VERSION_rrfs.2026112601-05.2dfld.na.tar')
        with self.assertRaisesRegex(ValueError, 'before 2026-11-03'):
            forecast_location('forecasts/' + self.rel.replace('20261126', '20240506'))

    def test_explicit_opt_in_and_experiment_protection(self):
        self.cfg['input']['root'] = '/experimental'
        with self.assertRaisesRegex(ValueError, 'experimental inputs'):
            forecast_defaults(self.cfg, self.machine)
        self.cfg['input']['root'] = 'archive'
        self.cfg['model']['id'] = 'my_experiment'
        with self.assertRaisesRegex(ValueError, 'custom experiments'):
            forecast_defaults(self.cfg, self.machine)
        self.cfg['archive']['forecasts'] = False
        forecast_defaults(self.cfg, self.machine)
        self.assertEqual(self.cfg['input']['root'], 'archive')

    def test_local_cache_and_grid2obs_primary(self):
        forecast_defaults(self.cfg, self.machine)
        local = self.root / 'local'
        task = dict(var_set_num=0, forecast_inputs={'0': dict(source=str(local), evs_relative=self.rel)},
                    source=str(local))
        local.write_bytes(GRIB)
        self.assertEqual(forecast_requirements(task, self.cfg), [])
        local.unlink()
        req = forecast_requirements(task, self.cfg)[0]
        self.assertEqual(req['relative'], 'forecasts/' + self.rel)
        path = Path(task['source'])
        self.assertEqual(path, self.root / 'forecasts' / self.rel)
        self.assertFalse(path.exists())
        path.parent.mkdir(parents=True)
        path.write_bytes(GRIB)
        self.assertEqual(forecast_requirements(task, self.cfg), [])

    def test_native_na_and_rap(self):
        self.cfg['model'] = dict(verification_profile='rrfs')
        self.cfg['experiment']['domain'] = 'na'
        self.cfg['input']['products'] = ['surface']
        req = native_requirements(self.cfg, self.machine)[0]
        self.assertTrue(req['relative'].endswith('.na.grib2'))
        self.cfg['model'] = dict(verification_profile='rap')
        self.cfg['experiment']['domain'] = 'conus'
        self.cfg['input']['products'] = ['awip32']
        req = native_requirements(self.cfg, self.machine)[0]
        self.assertTrue(req['relative'].endswith('awip32f03.grib2'))

    def test_archive_selection_requires_exact_grid(self):
        inv = Inventory('/standard', {'5year': '/five'})
        rel = 'forecasts/' + self.rel
        name = 'com_rrfs_v1.0_rrfs.2026112600.m001.2dfld.conus.tar'
        member = './' + self.rel
        with patch('ush.stats.hpss.listing', side_effect=[name, inventory_text({member: GRIB})]) as call:
            arch, selected, destination = inv.select(dict(product='forecast', relative=rel))
            self.assertTrue(arch.startswith('/five/'))
            self.assertEqual((selected, destination), (member, rel))
            self.assertEqual(inv.index(arch)[member], len(GRIB))
            self.assertEqual(call.call_count, 2)
        inv = Inventory('/standard', {'5year': '/five'})
        with patch('ush.stats.hpss.listing', return_value=name.replace('.conus.tar', '.na.tar')):
            with self.assertRaisesRegex(ValueError, 'exact operational forecast unavailable'):
                inv.select(dict(product='forecast', relative=rel))


if __name__ == '__main__':
    unittest.main()
