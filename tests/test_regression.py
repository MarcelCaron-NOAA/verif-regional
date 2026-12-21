"""Scientific anchors and reproducibility checks independent of WCOSS2."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
import yaml
from test_plotting import fixture, HEADER
sys.path.insert(0, str(Path(__file__).parent/"integration"))
from compare_met_stats import compare, files, main, records
from ush import job_control as jc
from ush.reproducibility import (snapshot, verify_snapshot, setup_path,
                                 staged_inputs, verify_inputs)
from ush.plots.configuration import resolve
from scripts.plots.run import run, managed_plot


class RegressionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_stat_comparison_coverage_and_duplicate_cases(self):
        fixture(self.root)
        original = self.root/'control/test.stat'
        reference = self.root/'reference.stat'
        data = original.read_text().splitlines()[1:]
        reference.write_text(HEADER+'\n'+'\n'.join(data)+'\n')
        generated = self.root/'generated.stat'

        def write(rows):
            generated.write_text(HEADER+'\n'+'\n'.join(rows)+'\n')
            return records(files([generated]))

        ref = records(files([reference]))
        self.assertFalse(any(compare(ref, write(reversed(data))).values()))
        self.assertEqual(len(compare(ref, write(data[1:]))['missing']), 1)
        self.assertFalse(any(compare(ref, write(data[1:]), subset=True).values()))
        repeated = compare(ref, write(data + [data[0]]))
        self.assertEqual(len(repeated['duplicate_generated']), 1)
        changed = data[0].split()
        changed[-1] = '999'
        result = compare(ref, write([' '.join(changed)] + data[1:]))
        self.assertEqual(len(result['changed']), 1)
        extra = data[0].replace(' hrrr ', ' new ', 1)
        self.assertEqual(len(compare(ref, write(data + [extra]))['extra']), 1)
        write([row.replace(' hrrr ', ' alias ', 1) for row in data])
        with redirect_stdout(StringIO()):
            self.assertEqual(main([str(reference), str(generated), '--ignore-model']), 0)
        write(data[1:])
        with redirect_stdout(StringIO()) as log:
            self.assertEqual(main([str(reference), str(generated)]), 1)
        self.assertIn('Missing: 1', log.getvalue())

    def test_managed_discovery_only_current_generation(self):
        out = self.root/'experiment'
        jc.experiment(out,'stats',{'request':'one'},{'name':'experiment'})
        for attempt in ('001','002'):
            folder = out/'.published/stats/model/case'/attempt/'stats'
            folder.mkdir(parents=True)
            (folder/'result.stat').write_text(attempt)
        dest = out/'.published/stats/model/case/002/stats'
        jc.link_output(out/'stats/model/case',dest)
        self.assertEqual(files([out]), [dest/'result.stat'])
        self.assertEqual(files([out, dest]), [dest/'result.stat'])

    def test_source_snapshot_and_input_identity(self):
        source = self.root/'checkout'
        script = source/'parm/machines/site.sh'
        script.parent.mkdir(parents=True)
        script.write_text('original')
        jobs = self.root/'output/jobs'
        first = snapshot(source,jobs)
        self.assertEqual(first,snapshot(source,jobs))
        script.write_text('changed checkout')
        second = snapshot(source,jobs)
        self.assertNotEqual(first['root'],second['root'])
        self.assertEqual(Path(setup_path(script,source,first)).read_text(),'original')
        verify_snapshot(first)
        Path(setup_path(script,source,first)).chmod(0o644)
        Path(setup_path(script,source,first)).write_text('tampered')
        with self.assertRaisesRegex(RuntimeError,'snapshot changed'):
            verify_snapshot(first)

        scratch = self.root/'scratch'
        (scratch/'input').mkdir(parents=True)
        obs = self.root/'input.bufr'
        obs.write_bytes(b'bufr')
        (scratch/'input/observation').symlink_to(obs)
        inventory = staged_inputs(scratch)
        self.assertEqual(inventory[0]['path'],str(obs))
        verify_inputs(scratch,inventory)
        obs.write_bytes(b'different')
        with self.assertRaisesRegex(RuntimeError,'Staged input changed'):
            verify_inputs(scratch,inventory)

    def test_preparation_cache_identity_survives_source_snapshots(self):
        from importlib.util import module_from_spec, spec_from_file_location
        from scripts.stats.prepared_cache import cache_key
        repo=Path(__file__).resolve().parents[1]
        a=snapshot(repo,self.root/'first/jobs')
        b=snapshot(repo,self.root/'second/jobs')
        obs=self.root/'obs.bufr'
        obs.write_bytes(b'bufr')
        info={'evs_root':str(self.root)}
        keys=[]
        for bundle in (a,b):
            root=Path(bundle['root'])
            spec=spec_from_file_location('cache_snapshot',root/'scripts/stats/prepared_cache.py')
            module=module_from_spec(spec)
            spec.loader.exec_module(module)
            keys.append(module.cache_key(info,'pb2nc',[obs],[root/'scripts/stats/run_grid2obs.sh'],{},['obs.nc']))
        self.assertEqual(keys[0],keys[1])
        self.assertEqual(keys[0],cache_key(info,'pb2nc',[obs],[repo/'scripts/stats/run_grid2obs.sh'],{},['obs.nc']))

    def test_stats_staging_records_source_and_inputs(self):
        from drivers import driver
        repo=Path(driver.__file__).resolve().parents[1]
        out=self.root/'experiment'
        jobs=out/'jobs/rrfs/case'
        bundle=snapshot(repo,out/'jobs')
        with jc.lock(jobs):
            value,_=jc.reserve(jobs,self.root/'scratch',Path('experiment/case'))
        obs=self.root/'obs.bufr'
        obs.write_bytes(b'bufr')
        setup=repo/'parm/machines/wcoss2_env.sh'
        task=dict(job_dir=str(jobs),output_dir=str(out),case='case',forecast_id='rrfs',
                  experiment='experiment',domain='conus',fhr=6,evs_root=str(repo/'evs'),
                  env_setup=str(setup),fix_root=str(self.root),machine={'name':'WCOSS2'},
                  scratch={'keep_on_success':False},resources={'account':'a','queue':'dev','cpus':1,'threads':1,'memory':'1gb','walltime':'00:10:00'})
        def stage(child):
            work=Path(child['run_dir'])
            (work/'input').mkdir()
            (work/'input/obs').symlink_to(obs)
            p=work/'manifest.json'
            jc.atomic_json(p, child)
            return p
        with redirect_stdout(StringIO()):
            script=driver.stage_attempt(task,stage,value,{'name':'test'},bundle)
        info=jc.read_json(script.parent/'attempt.json')
        manifest=jc.read_json(script.parent/'manifest.json')
        self.assertEqual(manifest['staged_inputs'][0]['path'],str(obs))
        self.assertEqual(info['source_snapshot']['digest'],bundle['digest'])
        self.assertIn(str(Path(bundle['root'])/'scripts/run_attempt.py'),script.read_text())
        self.assertIn(str(Path(bundle['root'])/'parm/machines/wcoss2_env.sh'),script.read_text())
        self.assertEqual(info['command'][1],str(Path(bundle['root'])/'scripts/stats/run_grid2obs.sh'))

    def test_submitted_plot_executes_saved_source(self):
        cfg=resolve(fixture(self.root))
        cfg['plots']=cfg['plots'][:1]
        setup=self.root/'setup.sh'
        setup.write_text('export MET_TABLES='+str(self.root/'tables')+'\n')
        site=self.root/'machine.yaml'
        site.write_text(yaml.safe_dump({'scheduler':'pbs','resources':{'account':'test','queue':'dev','cpus':1,'threads':1,'memory':'1gb','walltime':'00:10:00'},'environment':{'setup_script':str(setup)}}))
        cfg['machine']={'profile':str(site)}
        with patch('ush.job_control.submit',return_value='123.server'):
            managed_plot(cfg,'run',pbs=True)
        out=self.root/'output/test'
        folder=out/'jobs/attempts/001'
        info=jc.read_json(folder/'attempt.json')
        code=Path(info['source_snapshot']['root'])
        job=(folder/'run.pbs').read_text()
        self.assertIn(str(code/'scripts/run_attempt.py'),job)
        self.assertIn(str(code/'scripts/plots/run.py'),str(info['command']))
        import os
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        proc=subprocess.run(['bash',str(folder/'run.pbs')],env=env,capture_output=True,text=True)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
        manifest=jc.published(out/'jobs')
        self.assertEqual(manifest['source_snapshot']['digest'],info['source_snapshot']['digest'])
        self.assertIn('numpy',manifest['runtime_versions']['packages'])
        self.assertTrue((folder/'published_manifest.json').is_file())
        self.assertEqual(jc.state(out/'jobs'),'completed')

    def test_exact_self_comparison_and_independent_scores(self):
        request=fixture(self.root)
        raw=yaml.safe_load(request.read_text())
        # Compare two aliases of the same observed cases through every plot
        # type, not just the raw input comparator.
        raw['datasets']['experiment']['files']=raw['datasets']['control']['files']
        request.write_text(yaml.safe_dump(raw))
        cfg=resolve(request)
        with redirect_stdout(StringIO()):
            run(cfg,'aggregate')
        out=self.root/'output/test'
        entries=jc.published(out/'jobs')['entries']
        self.assertEqual(len(entries),8)
        for item in entries:
            frame=pd.read_csv(out/'plot_data'/f'{item["name"]}.csv')
            a=frame.query('DATASET_ID=="control"').drop(columns='DATASET_ID').reset_index(drop=True)
            b=frame.query('DATASET_ID=="experiment"').drop(columns='DATASET_ID').reset_index(drop=True)
            pd.testing.assert_frame_equal(a,b)
            t=item['spec']['type']
            if t=='fhrmean':
                np.testing.assert_allclose(a.VALUE,[2.,3.])
                self.assertTrue((a.FORECAST_COUNT==2).all())
                self.assertTrue((a.MATCHED_PAIRS==200).all())
            elif t=='roc':
                np.testing.assert_allclose(a.POD,[1.,.5,0.])
                np.testing.assert_allclose(a.POFD,[1.,.125,0.])
            elif t=='nbrscale':
                np.testing.assert_allclose(a.VALUE,[.26,.46,.66])
            elif t=='perfdiag':
                np.testing.assert_allclose(a.query('METRIC=="POD"').VALUE,18/28)
                np.testing.assert_allclose(a.query('METRIC=="SR"').VALUE,18/25)
                self.assertTrue((a.EVENT_COUNT==2).all())

    def test_plot_scan_rejects_input_changed_during_read(self):
        from ush.plots import ingestion
        cfg=resolve(fixture(self.root))
        original=ingestion.read_stat
        def changed(*args,**kwargs):
            result=original(*args,**kwargs)
            with args[0][0].open('a') as stream:
                stream.write('\n')
            return result
        with patch.object(ingestion,'read_stat',side_effect=changed), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ValueError,'STAT input changed while reading'):
                ingestion.load_family(cfg,'grid2obs',self.root/'tables')

    def test_equalized_cases_are_not_equal_observation_populations(self):
        request=fixture(self.root)
        raw=yaml.safe_load(request.read_text())
        raw['plots']=raw['plots'][:1]
        request.write_text(yaml.safe_dump(raw))
        exp=self.root/'experiment/test.stat'
        data=exp.read_text().splitlines()
        # Remove one forecast case at lead 12; keep a different observation
        # count on the other case. Case intersection is per plotted lead.
        selected=[]
        removed=False
        for line in data:
            row=line.split()
            if row[0]!='VERSION' and row[3]=='120000' and row[9:12]==['TMP','K','Z2']:
                if not removed:
                    removed=True
                    continue
                row[24]='50'
            selected.append(' '.join(row))
        exp.write_text('\n'.join(selected)+'\n')
        with redirect_stdout(StringIO()):
            run(resolve(request),'aggregate')
        out=self.root/'output/test'
        entry=jc.published(out/'jobs')['entries'][0]
        df=pd.read_csv(out/'plot_data'/f'{entry["name"]}.csv')
        lead12=df.query('X==12')
        self.assertEqual(set(lead12.FORECAST_COUNT),{1})
        self.assertEqual(set(lead12.MATCHED_PAIRS),{50,100})
        self.assertEqual(set(df.query('X==24').FORECAST_COUNT),{2})


if __name__ == '__main__':
    unittest.main()
