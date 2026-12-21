"""Curated requests and the preserved development cases are valid offline."""
import os
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from drivers import driver
from scripts.plots.run import check_requests, execution_settings
from ush.configuration import read_yaml
from ush.job_config import resource_settings, scratch_settings
from ush.plots.configuration import resolve as plot_resolve
from ush.stats.configuration import resolve as stats_resolve
from ush.stats.evs_dependencies import missing_dependencies
from ush.stats.forecast_history import native_requirements
from ush.task_planner import check_forecast_paths

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / 'parm/examples'
LEGACY = ROOT / 'tests/fixtures/legacy_requests'


class ExampleTests(unittest.TestCase):
    def setUp(self):
        user = patch.dict(os.environ, {'USER': 'example_test'})
        user.start()
        self.addCleanup(user.stop)

    def test_curated_plot_requests(self):
        types, families = set(), set()
        for path in sorted((EXAMPLES / 'plots').glob('*.yaml')):
            if path.name == 'render_style.yaml':
                continue
            with self.subTest(path=path.name):
                raw = read_yaml(path)
                self.assertIn('plotting', raw)
                self.assertIn('models', raw)
                self.assertNotIn('datasets', raw)
                cfg = plot_resolve(path)
                with redirect_stdout(StringIO()):
                    warnings = check_requests(cfg, report=True)
                self.assertEqual(warnings, [])
                execution_settings(cfg, require_machine=False)
                types.update(p['type'] for p in cfg['plots'])
                families.update(p['family'] for p in cfg['plots'])
        self.assertEqual(types, {'fhrmean', 'vhrmean', 'timeseries', 'threshmean',
                                 'vertprof', 'perfdiag', 'nbrscale', 'roc'})
        self.assertEqual(families, {'grid2obs', 'precip', 'snowfall', 'radar', 'severe'})
        self.assertEqual(set(read_yaml(EXAMPLES / 'plots/render_style.yaml')),
                         {'appearance', 'styles'})

    def test_curated_stats_requests(self):
        families = set()
        for folder in ('stats', 'retros'):
            for path in sorted((EXAMPLES / folder).glob('*.yaml')):
                with self.subTest(path=path.relative_to(EXAMPLES)):
                    raw = read_yaml(path)
                    self.assertIn('models', raw)
                    self.assertNotIn('experiment', raw)
                    configs = stats_resolve(path, raw, 'plan' if 'verification' in raw else 'fetch')
                    for cfg, canonical in configs:
                        self.assertTrue(canonical)
                        machine_path = Path(cfg['machine']['profile'])
                        machine = read_yaml(machine_path)
                        resource_settings(machine, cfg.get('resources'))
                        if 'verification' in cfg:
                            families.update(cfg['verification'])
                            scratch_settings(machine, cfg.get('scratch'), machine_path,
                                             cfg['output']['root'])
                        else:
                            self.assertTrue(native_requirements(cfg, machine))
        self.assertEqual(families, {'grid2obs', 'precip', 'snowfall', 'radar', 'severe'})

    def test_curated_stats_planning(self):
        evs = Path(os.getenv('VERIF_REGIONAL_EVS_ROOT', str(ROOT / 'evs')))
        if not (evs / 'ush/cam').is_dir():
            self.skipTest('Initialize the EVS submodule or set VERIF_REGIONAL_EVS_ROOT')
        for path in sorted(EXAMPLES.rglob('*.yaml')):
            if path.parent.name not in ('stats', 'retros'):
                continue
            raw = read_yaml(path)
            if 'verification' not in raw:
                continue
            with self.subTest(path=path.relative_to(EXAMPLES)):
                tasks = []
                for cfg, canonical in stats_resolve(path, raw, 'plan'):
                    machine_path = Path(cfg['machine']['profile'])
                    machine = read_yaml(machine_path)
                    planned, _ = driver.plan_tasks(cfg, canonical, path,
                                                    SimpleNamespace(evs_root=str(evs)),
                                                    machine, machine_path)
                    tasks.extend(task for task, _, _ in planned)
                self.assertTrue(tasks)
                check_forecast_paths(tasks)
                self.assertEqual(len({t['run_dir'] for t in tasks}), len(tasks))
                for task in tasks:
                    self.assertEqual(missing_dependencies(task), [])

    def test_legacy_request_compatibility(self):
        # All former examples remain parseable, including the 13 numerical/
        # visual validation requests. This does not read or verify actual data.
        fixtures = sorted(LEGACY.rglob('*.yaml'))
        self.assertGreaterEqual(len(fixtures), 73)
        for n in range(1, 14):
            self.assertTrue((LEGACY / f'plot_example{n}.yaml').is_file())
        for path in fixtures:
            with self.subTest(path=path.relative_to(LEGACY)):
                raw = read_yaml(path)
                if 'plotting' in raw or 'plots' in raw:
                    cfg = plot_resolve(path)
                    check_requests(cfg)
                    self.assertTrue(Path(cfg['machine']['profile']).is_file())
                else:
                    configs = stats_resolve(path, raw, 'plan' if 'verification' in raw else 'fetch')
                    self.assertTrue(configs)
                    for cfg, _ in configs:
                        self.assertTrue(Path(cfg['machine']['profile']).is_file())

    def test_native_example_pairings(self):
        for stats_file, plot_file in (
            ('stats/multi_model.yaml', 'plots/native_stats.yaml'),
            ('retros/experimental_comparison.yaml', 'plots/experimental_comparison.yaml'),
        ):
            with self.subTest(plot_file=plot_file):
                raw = read_yaml(EXAMPLES / stats_file)
                configs = stats_resolve(EXAMPLES / stats_file, raw, 'plan')
                cfg = plot_resolve(EXAMPLES / plot_file)
                self.assertEqual(set(cfg['datasets']), {item['model']['id'] for item, _ in configs})
                output = Path(configs[0][0]['output']['root']) / raw['name']
                for d in cfg['datasets'].values():
                    self.assertEqual(d['source'], 'verif_regional')
                    self.assertEqual(Path(d['root']), output)


if __name__ == '__main__':
    unittest.main()
