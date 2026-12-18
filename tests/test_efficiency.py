"""Regression tests for early rejection, equalization, and preparation reuse."""
import collections
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from scripts.stats.prepared_cache import prepared_root, reuse
from ush.plots.equalization import equalize, CASE
from ush.plots.ingestion import read_stat
from ush.plots.plot_specs import requests
from ush.plots.pruning import HeaderFilter
from ush.plots.configuration import resolve
from ush.stats.evs_catalog import check_field
from test_plotting import fixture, HEADER, LAYOUTS


class EfficiencyTests(unittest.TestCase):
    def test_mixed_schema_aliases_and_inspection(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); cfg=resolve(fixture(root))
            cfg['plots']=[dict(type='fhrmean',family='grid2obs',observation='metar',
                               variables=['TMP2m'],metrics=['RMSE'],forecast_hours=[12,24])]
            dataset=cfg['datasets']['control']
            dataset['record_aliases']={'FCST_VAR':{'TEMP_ALIAS':'TMP'}}
            # Exercise version-dependent positions, including a legacy layout
            # without units, changed order, mixed whitespace and heading lines.
            columns=HEADER.split()
            older=[c for c in columns if c not in ('FCST_UNITS','OBS_UNITS')]
            older.remove('FCST_VAR'); older.insert(5,'FCST_VAR')
            (root/'tables/met_header_columns_V11.0.txt').write_text('\n'.join(
                f'V11.0 : STAT : {k} : {" ".join(older)} {v}' for k,v in LAYOUTS.items()))
            line=next(line for line in (root/'control/test.stat').read_text().splitlines() if ' TMP K Z2 ' in line)
            fields=line.split(); values=dict(zip(columns,fields)); values['VERSION']='V11.0.2'; values['FCST_VAR']='TEMP_ALIAS'
            old='\t'.join(values[c] for c in older)+' '+ ' '.join(fields[len(columns):])
            mixed=root/'mixed.stat'
            mixed.write_text('VERSION\n'+line+'\n'+old+'\n# SL1L2 comment\n'+line+'\n')
            specs=list(requests(cfg))
            pred=HeaderFilter(cfg,specs,dataset)
            actual=read_stat([mixed],'control','hrrr',root/'tables',predicate=pred)
            reference=read_stat([mixed],'control','hrrr',root/'tables',predicate=lambda p,t,k:pred(p,t,k))
            pd.testing.assert_frame_equal(actual,reference)
            self.assertEqual(list(actual.FCST_VAR),['TMP','TEMP_ALIAS','TMP'])
            inv1,inv2=collections.defaultdict(int),collections.defaultdict(int)
            read_stat([mixed],'control','hrrr',root/'tables',predicate=pred,inventory=inv1)
            read_stat([mixed],'control','hrrr',root/'tables',predicate=lambda p,t,k:pred(p,t,k),inventory=inv2)
            self.assertEqual(inv1,inv2)
            # A malformed payload on a requested row is still an error.
            mixed.write_text(line.rsplit(' ',1)[0]+' BAD\n')
            with self.assertRaisesRegex(ValueError,'mixed.stat:1'):
                read_stat([mixed],'control','hrrr',root/'tables',predicate=pred)

    def test_equalization_matches_reference_order_and_partial_x(self):
        rows=[]
        for x in (3,2,1):
            for dataset in ('b','a','c'):
                if x==3 and dataset=='c': continue
                for case in (3,1,2):
                    if dataset=='b' and case==2: continue
                    row={k:case for k in CASE}
                    row['OBS_LEV']=None
                    rows.append(dict(row,X=x,DATASET_ID=dataset,SOURCE_FILE='source',TOTAL=100))
        frame=pd.DataFrame(rows)
        frame=pd.concat([frame,frame.iloc[:1].assign(SOURCE_FILE='duplicate')],ignore_index=True)
        for require_all in (False,True):
            expected=[]
            clean=frame.drop_duplicates(subset=[c for c in frame if c!='SOURCE_FILE'])
            for x,g in clean.groupby('X',sort=True):
                groups={name:part for name,part in g.groupby('DATASET_ID')}
                if require_all and len(groups)!=3: continue
                indexes={name:pd.MultiIndex.from_frame(part[CASE]) for name,part in groups.items()}
                common=None
                for idx in indexes.values():
                    common=idx if common is None else common.intersection(idx)
                for name,gp in groups.items():
                    expected.append(gp.loc[indexes[name].isin(common)])
            pd.testing.assert_frame_equal(equalize(frame,['a','b','c'],require_all_x=require_all),
                                          pd.concat(expected,ignore_index=True))

    def test_grib_inventory_shared(self):
        with tempfile.TemporaryDirectory() as d:
            src=str(Path(d)/'forecast'); Path(src).write_bytes(b'GRIB')
            result=subprocess.CompletedProcess([],0,'1:0:TMP:2 m above ground:\n2:0:DPT:2 m above ground:\n','')
            inventory={}
            def entry(var):
                return dict(definition=dict(var1_fcst_name=var,var1_fcst_levels='Z2'))
            with patch('shutil.which',return_value='wgrib2'), patch('subprocess.run',return_value=result) as run:
                self.assertEqual(check_field(src,entry('TMP'),inventory),'present')
                self.assertEqual(check_field(src,entry('DPT'),inventory),'present')
                self.assertIn('MISSING',check_field(src,entry('UGRD'),inventory))
                run.assert_called_once_with(['wgrib2',src,'-s'],capture_output=True,text=True)

    def test_cache_hit_source_change_failure_and_privacy(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); cache=root/'private'
            src=root/'source'; src.write_bytes(b'original')
            dep=root/'conf'; dep.write_text('one')
            (root/'work').mkdir()
            cfg=dict(output=dict(root=str(root)),observations=dict(prepared_cache=str(cache)))
            self.assertEqual(prepared_root(cfg),str(cache))
            self.assertFalse(cache.exists())  # plan creates nothing
            info=dict(evs_root=str(root),run_dir=str(root),prepared_cache=str(cache))
            called=[]
            def process(i, fail=False, settings=None):
                out=root/str(i)/'obs.nc'
                def produce():
                    called.append(i)
                    if fail: raise RuntimeError('failed producer')
                    out.parent.mkdir()
                    out.write_bytes(src.read_bytes())
                hit=reuse(info,'pb2nc',[src],[dep],settings or {'valid':'2026121512'},[out],produce)
                self.assertEqual(out.read_bytes(),src.read_bytes())
                return hit
            self.assertFalse(process(1))
            self.assertTrue(process(2))
            self.assertEqual(called,[1])
            self.assertEqual(cache.stat().st_mode & 0o777,0o700)
            src.write_bytes(b'changed')
            self.assertFalse(process(3))
            self.assertTrue(process(4))
            dep.write_text('two')
            self.assertFalse(process(5))
            with self.assertRaisesRegex(RuntimeError,'failed producer'):
                process(6,True,{'valid':'different'})
            self.assertFalse(process(7,settings={'valid':'different'}))
            # Corruption is never a successful reuse.
            last=json.loads((root/'work/prepared_observations.jsonl').read_text().splitlines()[-1])
            (Path(last['entry'])/'0').write_bytes(b'corrupt')
            with self.assertRaisesRegex(RuntimeError,'checksum mismatch'):
                process(8,settings={'valid':'different'})
            self.assertFalse((root/'8/obs.nc').exists())
            cache.chmod(0o755)
            with self.assertRaisesRegex(ValueError,'private'):
                prepared_root(cfg)


if __name__=='__main__':
    unittest.main()
