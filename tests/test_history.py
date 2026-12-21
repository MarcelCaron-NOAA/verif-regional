"""Synthetic HPSS inventories and transfer tests (no access to the tape system)."""
import datetime as dt
import gzip
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ush.stats.history import metar_path, requirements, cache_root
from ush.stats.hpss import Inventory, location, member_index, retrieve, transfer


GRIB = b'GRIBxxx\x02' + b'payload' + b'7777'
DAY = '20240506'
CCPA = 'ccpa/ccpa.' + DAY + '/12/ccpa.t12z.03h.hrap.conus.gb2'
HOURS = ['ccpa/ccpa.' + DAY + '/12/ccpa.t%02dz.01h.hrap.conus.gb2' % h for h in (10, 11, 12)]
ARCHIVE = 'com_ccpa_v4.2_ccpa.' + DAY + '.tar'


def inventory_text(members):
    return '\n'.join(f'HTAR: -rw-rw-r--  ops.prod/prod {len(data)} 2024-05-06 12:00  {name}'
                     for name, data in members.items()) + '\nHTAR: HTAR SUCCESSFUL\n'


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(archive=dict(root=str(self.root)), observations={})

    def test_fetch_default_submits_and_preview_does_not(self):
        from types import SimpleNamespace
        from ush.stats.hpss import fetch
        config=self.root/'request.yaml'
        config.write_text('test: true')
        args=SimpleNamespace(preview=True,pbs=False,execute=False,config=config,evs_root=None)
        machine={'scheduler':'pbs','resources':{'account':'TEST'},
                 'transfer':{'logs':str(self.root/'logs')}}
        needs=[dict(product='prepbufr',relative='obsproc/nam.20240506/nam.t12z.prepbufr.tm03')]
        with patch('ush.stats.hpss.subprocess.run') as run:
            self.assertEqual(fetch(args,self.cfg,machine,needs),0)
            run.assert_not_called()
            self.assertFalse((self.root/'logs').exists())
            args.preview=False
            self.assertEqual(fetch(args,self.cfg,machine,needs),0)
            self.assertEqual(run.call_args[0][0][0],'qsub')
            run.assert_called_once()
            run.reset_mock()
            self.assertEqual(fetch(args,self.cfg,machine,[]),0)
            run.assert_not_called()

    def test_storage_date_and_version_patterns(self):
        self.assertEqual(location(CCPA), (DAY, 'com_ccpa_VERSION_ccpa.' + DAY + '.tar',
                                         './12/ccpa.t12z.03h.hrap.conus.gb2'))
        self.assertEqual(metar_path(dt.datetime(2024, 5, 6, 21), 'auto'),
                         'nam.20240507/nam.t00z.prepbufr.tm03')
        self.assertEqual(metar_path(dt.datetime(2026, 7, 13, 3), 'auto'),
                         'rrfs.20260713/rrfs.t03z.prepbufr.tm00')
        self.assertEqual(location('obsproc/nam.20240507/nam.t00z.prepbufr.tm03')[0], '20240507')
        self.assertEqual(location('obsproc/gdas.20240506/12/atmos/gdas.t12z.prepbufr')[1],
                         'com_obsproc_VERSION_gdas.20240506_12.obsproc_gdas.tar')
        self.assertEqual(location('obsproc/rrfs.20261209/rrfs.t08z.prepbufr.tm00')[1],
                         'com_obsproc_VERSION_rrfs.2026120906-11.obsproc_bufr.tar')

    def test_cache_configuration(self):
        self.assertIsNone(cache_root({}))
        self.assertEqual(cache_root(self.cfg), self.root)
        self.assertEqual(cache_root({'archive': {'cache': str(self.root)}}), self.root)
        with self.assertRaisesRegex(ValueError, 'not both'):
            cache_root({'archive': {'root': str(self.root), 'cache': str(self.root)}})
        for bad in ('relative', '/', '$UNDEFINED_TEST_DIR', None, 123):
            with self.assertRaises(ValueError):
                cache_root({'archive': {'root': bad}})
        with patch.dict('os.environ', {'HISTORY_TEST_ROOT': str(self.root)}):
            self.assertEqual(cache_root({'archive': {'root': '${HISTORY_TEST_ROOT}'}}), self.root)

    def test_local_input_wins_and_only_requested_inputs(self):
        local = self.root / 'local'
        local.write_bytes(GRIB)
        task = dict(obs_type='ccpa', verification_case='precip', vdate=DAY, vhour='12',
                    accumulation=3, ccpa_inputs=[dict(source=str(local))], obs_acc=3)
        self.assertEqual(requirements(task, self.cfg), [])
        local.unlink()
        needs = requirements(task, self.cfg)
        self.assertEqual(len(needs), 1)
        self.assertEqual(needs[0]['alternatives'], [[CCPA], HOURS])
        self.assertEqual(task['ccpa_inputs'][0]['source'], str(self.root / CCPA))
        self.assertEqual(task['obs_acc'], 3)
        self.assertEqual(task['ccpa_inputs'][0]['relative'], 'atmos.20240506/ccpa/ccpa.t12z.03h.hrap.conus.gb2')
        self.assertFalse((self.root / 'ccpa').exists())

    def test_midnight_ccpa(self):
        task = dict(obs_type='ccpa', verification_case='precip', vdate='20240507', vhour='00',
                    accumulation=3, ccpa_inputs=[dict(source='/not-present')], obs_acc=3)
        needs = requirements(task, self.cfg)
        files = needs[0]['alternatives'][1]
        self.assertEqual(files, ['ccpa/ccpa.20240507/00/ccpa.t%02dz.01h.hrap.conus.gb2' % h for h in (22, 23, 0)])

    def test_ambiguity_and_bad_listing(self):
        inv = Inventory('/archive')
        with patch('ush.stats.hpss.listing', return_value=ARCHIVE + ' ' + ARCHIVE.replace('v4.2', 'v5.0')):
            with self.assertRaisesRegex(ValueError, 'expected one'):
                inv.archive(DAY, location(CCPA)[1])
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            member_index('HTAR: -rw-rw-r-- ops.prod/prod 123 2024-05-06 12:00 ./file')
        member = './file'
        line = inventory_text({member: GRIB})
        self.assertIsNone(member_index(line + line)[member])

    def test_group_fallback_and_reuse(self):
        entries = {location(rel)[2]: GRIB for rel in HOURS}
        requests = [dict(product='buckets', relative=CCPA, alternatives=[[CCPA], HOURS])]
        def fake(*args):
            return ARCHIVE if args[0] == 'hsi' else inventory_text(entries)
        def extract(args, cwd, **kwargs):
            for member in args[3:]:
                path = Path(cwd) / member
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(entries[member])
        with patch('ush.stats.hpss.listing', side_effect=fake) as listing, \
                patch('ush.stats.hpss.subprocess.run', side_effect=extract) as call:
            retrieve(self.root, requests, '/archive')
            self.assertEqual(listing.call_count, 2)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(len(call.call_args.args[0][3:]), 3)
            self.assertFalse((self.root / CCPA).exists())
            self.assertEqual(len((self.root / 'history.jsonl').read_text().splitlines()), 3)
            for rel in HOURS:
                self.assertEqual((self.root / rel).read_bytes(), GRIB)
                self.assertEqual((self.root / rel).stat().st_mode & 0o777, 0o600)
            # Ordinary replanning recognizes a complete hourly group.
            task = dict(obs_type='ccpa', verification_case='precip', vdate=DAY, vhour='12',
                        accumulation=3, ccpa_inputs=[dict(source='/not-present')], obs_acc=3)
            self.assertEqual(requirements(task, self.cfg), [])
            self.assertEqual(task['obs_acc'], 1)
            self.assertEqual(call.call_count, 1)

    def test_no_partial_publish(self):
        members = {location(rel)[2]: (rel, len(GRIB)) for rel in HOURS[:2]}
        def extract(args, cwd, **kwargs):
            for i, member in enumerate(members):
                path = Path(cwd) / member
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(GRIB if i == 0 else b'truncated')
        with patch('ush.stats.hpss.subprocess.run', side_effect=extract):
            with self.assertRaisesRegex(ValueError, 'size'):
                transfer(self.root, '/archive.tar', members)
        self.assertFalse(any((self.root / rel).exists() for rel in HOURS))

    def test_radar_midnight(self):
        inv = Inventory('/archive')
        prefix = './upperair/mrms/conus/MergedReflectivityQCComposite/MergedReflectivityQCComposite_00.50_'
        stamps = ['20261208-235900', '20261209-000100', '20261209-001501']
        def index(archive):
            date = archive.split('/')[-2]
            return {prefix + stamp + '.grib2.gz': 123 for stamp in stamps if stamp.startswith(date)}
        with patch.object(inv, 'archive', side_effect=lambda day, pattern: f'/archive/{day}/{pattern}'), \
                patch.object(inv, 'index', side_effect=index):
            archive, member, rel = inv.radar(dict(relative='mrms/conus', variable='REFC',
                                                     valid='2026-12-09T00:00:00'))
        self.assertTrue(rel.endswith('20261208-235900.grib2.gz'))
        self.assertIn('/20261208/', archive)

    def test_missing_member_does_not_publish_or_stop_other_archive(self):
        missing = 'obsproc/rrfs.20261209/rrfs.t00z.prepbufr.tm00'
        needs = [dict(product='prepbufr', relative=missing), dict(product='ccpa', relative=CCPA)]
        def fake(*args):
            return ARCHIVE if args[0] == 'hsi' else inventory_text({location(CCPA)[2]: GRIB})
        def extract(args, cwd, **kwargs):
            path = Path(cwd) / location(CCPA)[2]
            path.parent.mkdir(parents=True)
            path.write_bytes(GRIB)
        with patch('ush.stats.hpss.listing', side_effect=fake), patch('ush.stats.hpss.subprocess.run', side_effect=extract):
            with self.assertRaisesRegex(ValueError, 'no matching archive'):
                retrieve(self.root, needs, '/archive')
        self.assertFalse((self.root / missing).exists())
        self.assertEqual((self.root / CCPA).read_bytes(), GRIB)


if __name__ == '__main__':
    unittest.main()
