"""Synthetic lifecycle tests: no scheduler, MET runtime or tape access required."""
import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ush import job_control as jc
from ush.job_config import resource_settings, scratch_settings, pbs_directives
from scripts.run_attempt import execute
from scripts.plots.run import run
from ush.plots.configuration import resolve
from ush.plots.ingestion import discover
from test_plotting import fixture


class JobManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.out=self.root/'experiment'
        self.jobs=self.out/'jobs/rrfs/2026121500_f012'
        self.cfg={'datasets':{'rrfs':{'source':'verif_regional','root':str(self.out),'model':'rrfs'}}}

    def reserve(self, force=False, keep=False):
        jc.experiment(self.out,'stats',{'request':'one'},{'name':'experiment'})
        with jc.lock(self.jobs):
            value,_=jc.reserve(self.jobs,self.root/'scratch',Path('experiment/rrfs/case'),force=force)
        if value is None:
            return None
        scratch=Path(value['scratch'])
        (scratch/'work').mkdir()
        jc.atomic_json(scratch/'manifest.json',dict(experiment='experiment',forecast_id='rrfs',
                       verification_case='grid2obs',job_dir=str(self.jobs)))
        return dict(kind='stats',jobs=str(self.jobs),output=str(self.out),model='rrfs',
                    case='2026121500_f012',attempt=value['attempt'],scratch=str(scratch),
                    keep_on_success=keep)

    def write_stat(self, info, text='record'):
        (Path(info['scratch'])/'work/result.stat').write_text('VERSION MODEL\n'+text+'\n')

    def test_native_plot_warns_about_incomplete_source_tasks(self):
        from scripts.plots.run import native_source_warnings
        cfg=dict(self.cfg,plots=[{'family':'grid2obs'}])
        info=self.reserve()
        jc.atomic_json(self.out/'jobs/tasks.json',[
            'rrfs/2026121500_f012','other/2026121500_f012'])
        warnings=native_source_warnings(cfg)
        self.assertEqual(len(warnings),1)
        self.assertIn('staged=1',warnings[0])
        self.assertIn('source-wide',warnings[0])
        # Publication, not merely a final status, proves completion.
        self.write_stat(info)
        execute(info,callback=lambda:None)
        self.assertEqual(native_source_warnings(cfg),[])

    def test_resources_precedence_and_validation(self):
        machine=dict(account='old',memory='20gb',resources={'account':'new','cpus':4,'threads':2},
                     transfer={'memory':'1gb','queue':'dev_transfer'},scheduler='pbs')
        r=resource_settings(machine,{'memory':'6GB','threads':3})
        self.assertEqual((r['account'],r['memory'],r['cpus'],r['threads']),('new','6gb',4,3))
        self.assertIn('#PBS -l select=1:ncpus=4:ompthreads=3:mem=6gb',pbs_directives(r,'x',self.root/'log'))
        t=resource_settings(machine,transfer=True)
        self.assertEqual((t['queue'],t['memory'],t['cpus'],t['threads']),('dev_transfer','1gb',1,1))
        for invalid in ({'threads':5},{'memory':'0gb'},{'walltime':'01:60:00'},{'cpus':True}):
            with self.assertRaises(ValueError): resource_settings(machine,invalid)
        scratch=scratch_settings({'scratch':{'root':'tmp'}},{'keep_on_success':True},self.root/'machine.yaml',self.root)
        self.assertEqual(scratch,{'root':str(self.root/'tmp'),'keep_on_success':True})

    def test_failed_stats_retry_force_and_native_discovery(self):
        first=self.reserve()
        def fails():
            self.write_stat(first,'partial')
            raise RuntimeError('intentional failure')
        with self.assertRaisesRegex(RuntimeError,'intentional'):
            execute(first,callback=fails)
        self.assertEqual(jc.state(self.jobs),'failed')
        self.assertTrue(Path(first['scratch']).exists())
        with self.assertRaisesRegex(ValueError,'no nonempty STAT'):
            discover(self.cfg,'rrfs','grid2obs')
        second=self.reserve()
        self.assertEqual(second['attempt'],'002')
        execute(second,callback=lambda:self.write_stat(second,'complete'))
        self.assertEqual(jc.state(self.jobs),'completed')
        self.assertFalse(Path(second['scratch']).exists())
        files=discover(self.cfg,'rrfs','grid2obs')
        self.assertEqual(len(files),1)
        self.assertIn('complete',files[0].read_text())
        self.assertIsNone(self.reserve())
        third=self.reserve(force=True)
        with self.assertRaises(RuntimeError):
            execute(third,callback=lambda:(_ for _ in ()).throw(RuntimeError('force failed')))
        self.assertEqual(discover(self.cfg,'rrfs','grid2obs'),files)
        fourth=self.reserve()
        execute(fourth,callback=lambda:self.write_stat(fourth,'replacement'))
        replacement=discover(self.cfg,'rrfs','grid2obs')
        self.assertNotEqual(files,replacement)
        self.assertIn('replacement',replacement[0].read_text())
        self.assertIn('complete',files[0].read_text())
        self.assertEqual((self.out/'stats/rrfs/2026121500_f012/result.stat').resolve(),replacement[0])
        with self.assertRaisesRegex(ValueError,'different scientific configuration'):
            jc.experiment(self.out,'stats',{'request':'changed'})

    def test_changed_evs_dependency_blocks_before_scientific_runner(self):
        from ush.stats.evs_dependencies import provenance
        info = self.reserve()
        evs = self.root/'evs'
        evs.mkdir()
        config = evs/'science.conf'
        config.write_text('original')
        manifest = Path(info['scratch'])/'manifest.json'
        task = jc.read_json(manifest)
        task.update(evs_root=str(evs),required_evs_files=['science.conf'])
        task.update(provenance(task))
        jc.atomic_json(manifest,task)
        config.write_text('different')
        info['command'] = ['not-a-real-METplus-runner']
        with patch('scripts.run_attempt.subprocess.run') as runner:
            with self.assertRaisesRegex(RuntimeError,'EVS changed after staging'):
                execute(info)
            runner.assert_not_called()
        self.assertEqual(jc.state(self.jobs),'failed')
        self.assertTrue(Path(info['scratch']).is_dir())
        self.assertFalse((self.jobs/'manifest.json').exists())

    def test_header_only_output_never_published(self):
        info=self.reserve()
        with self.assertRaisesRegex(RuntimeError,'header-only'):
            execute(info,callback=lambda:self.write_stat(info,''))
        self.assertEqual(jc.state(self.jobs),'failed')
        self.assertFalse((self.jobs/'manifest.json').exists())

    def test_scheduler_status_and_unknown_submission(self):
        info=self.reserve()
        with jc.lock(self.jobs):
            with patch('ush.job_control.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout='123.server\n',stderr='')):
                jc.submit(self.jobs,info['attempt'],self.jobs/'run.pbs')
        for state,expected in [('Q','queued'),('R','running'),('F','failed')]:
            output=f'Job Id: 123.server\n    job_state = {state}\n    Exit_status = 2\n'
            with patch('ush.job_control.subprocess.run', return_value=SimpleNamespace(returncode=0,stdout=output,stderr='')):
                self.assertEqual(jc.state(self.jobs,query=True),expected)
        with patch('ush.job_control.subprocess.run',return_value=SimpleNamespace(returncode=1,stdout='',stderr='unknown job')):
            self.assertEqual(jc.state(self.jobs,query=True),'unknown')
            self.assertIsNone(self.reserve(force=True))
        with jc.lock(self.jobs):
            with patch('ush.job_control.scheduler_state',return_value='failed'):
                self.assertEqual(jc.refresh(self.jobs),'failed')
        self.assertEqual(jc.state(self.jobs,query=True),'failed')
        self.assertIsNotNone(self.reserve())

    def test_plot_retry_reuses_completed_aggregation_and_keep_scratch(self):
        cfg=resolve(fixture(self.root))
        cfg['plots']=cfg['plots'][:1]
        with redirect_stdout(io.StringIO()):
            with patch('scripts.plots.run.render_aggregated',side_effect=RuntimeError('render failed')):
                with self.assertRaisesRegex(RuntimeError,'render failed'):
                    run(cfg,'run')
        out=self.root/'output/test'
        jobs=out/'jobs'
        old=jc.status_record(jobs)
        self.assertEqual(old['state'],'failed')
        self.assertFalse((out/'plot_data').exists())
        self.assertTrue((Path(old['scratch'])/'plot-result/manifest.json').is_file())
        cfg['scratch']={'root':str(self.root/'new_scratch'),'keep_on_success':True}
        with redirect_stdout(io.StringIO()) as log:
            with patch('ush.plots.ingestion.load_family',side_effect=AssertionError('should reuse completed aggregation')):
                run(cfg,'run')
        self.assertIn('Reusing completed aggregation',log.getvalue())
        self.assertEqual(jc.state(jobs),'completed')
        self.assertTrue(Path(jc.status_record(jobs)['scratch']).is_dir())
        self.assertEqual(len(list((out/'plots').glob('*.png'))),1)
        self.assertEqual(len(list((out/'plot_data').glob('*.csv'))),1)
        with redirect_stdout(io.StringIO()):
            run(cfg,'run')
        self.assertEqual(jc.status_record(jobs)['attempt'],'002')
        changed=copy.deepcopy(cfg);changed['plots'][0]['metrics']=['ME']
        with self.assertRaisesRegex(ValueError,'different scientific configuration'):
            run(changed,'run',force=True)


if __name__=='__main__':
    unittest.main()
