import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from gateway_cli import cli
from gateway_cli.core.model_registry import Model
from gateway_cli.harnesses import HARNESSES


class EnvPathsRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root/'home'
        self.home.mkdir()
        self.cwd = self.root/'cwd'
        self.cwd.mkdir()
        old_cwd = Path.cwd()
        os.chdir(self.cwd)
        self.addCleanup(os.chdir, old_cwd)
        self.env = patch.dict(os.environ, {'HOME': str(self.home)}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        home = patch.object(Path, 'home', return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def test_xdg_absent_empty_and_value_control_app_and_opencode_paths(self):
        custom = self.root/'custom-xdg'
        for value, base in [(None, self.home/'.config'), ('', self.home/'.config'), (str(custom), custom)]:
            with self.subTest(value=value):
                os.environ.pop('XDG_CONFIG_HOME', None)
                if value is not None:
                    os.environ['XDG_CONFIG_HOME'] = value
                with patch.object(cli, 'os', types.SimpleNamespace(name='posix', environ=os.environ)):
                    self.assertEqual(cli.app_home(), base/'axurion')
                self.assertEqual(HARNESSES['opencode'].path(), base/'opencode'/'opencode.json')

    def test_pi_absent_empty_and_value_control_path(self):
        custom = self.root/'custom-pi'
        for value, base in [(None, self.home/'.pi'/'agent'), ('', self.home/'.pi'/'agent'), (str(custom), custom)]:
            with self.subTest(value=value):
                os.environ.pop('PI_CODING_AGENT_DIR', None)
                if value is not None:
                    os.environ['PI_CODING_AGENT_DIR'] = value
                self.assertEqual(HARNESSES['pi'].path(), base/'models.json')

    def test_empty_variables_write_to_home_not_cwd(self):
        os.environ.update({'XDG_CONFIG_HOME': '', 'PI_CODING_AGENT_DIR': ''})
        model = Model('example', {'context_window': 100, 'max_output_tokens': 20})
        with patch.object(cli, 'os', types.SimpleNamespace(name='posix', environ=os.environ)):
            app_home = cli.app_home()
        for adapter in (HARNESSES['opencode'], HARNESSES['pi']):
            adapter.sync(app_home, {'base_url': 'https://example.invalid/v1'}, [model], cli.atomic)
        self.assertTrue((self.home/'.config/opencode/opencode.json').is_file())
        self.assertTrue((self.home/'.pi/agent/models.json').is_file())
        self.assertTrue((self.home/'.config/axurion/harnesses/opencode.json').is_file())
        self.assertFalse((self.cwd/'opencode').exists())
        self.assertFalse((self.cwd/'models.json').exists())
        self.assertFalse((self.cwd/'axurion').exists())

    def test_orchestrator_uses_passed_xdg_not_process_environment(self):
        process = self.root/'process-xdg/opencode'
        child = self.root/'child-xdg/opencode'
        process.mkdir(parents=True)
        child.mkdir(parents=True)
        os.environ['XDG_CONFIG_HOME'] = str(process.parent)
        with patch.object(cli.orchestrator_kit, 'install', return_value=self.root/'kit'):
            for process_config, child_config, expected in [
                ({'default_agent': 'process'}, {}, 'orchestrator'),
                ({}, {'default_agent': 'child'}, None),
            ]:
                with self.subTest(child_config=child_config):
                    (process/'opencode.json').write_text(json.dumps(process_config))
                    (child/'opencode.json').write_text(json.dumps(child_config))
                    overrides = {}
                    cli.orchestrator_config(self.root, {'XDG_CONFIG_HOME': str(child.parent)}, overrides, False, self.root/'project', 'example')
                    self.assertEqual(overrides.get('default_agent'), expected)

    def test_orchestrator_absent_empty_and_value_use_correct_global_and_overlay_config(self):
        os.environ['XDG_CONFIG_HOME'] = str(self.root/'unrelated')
        custom = self.root/'custom-xdg'
        for value, base in [(None, self.home/'.config'), ('', self.home/'.config'), (str(custom), custom)]:
            for location in ('opencode.json', 'project/id/opencode.json'):
                with self.subTest(value=value, location=location):
                    config = base/'opencode'/location
                    config.parent.mkdir(parents=True, exist_ok=True)
                    config.write_text('{"default_agent":"chosen"}')
                    env = {} if value is None else {'XDG_CONFIG_HOME': value}
                    overrides = {}
                    with patch.object(cli.orchestrator_kit, 'install', return_value=self.root/'kit'):
                        cli.orchestrator_config(self.root, env, overrides, False, self.root/'project', 'example')
                    self.assertNotIn('default_agent', overrides)
                    self.assertIn('plugins', overrides)
                    config.unlink()

    def test_empty_xdg_does_not_read_cwd_global_or_overlay(self):
        for location in ('opencode.json', 'project/id/opencode.json'):
            config = self.cwd/'opencode'/location
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text('{"default_agent":"wrong"}')
        overrides = {}
        with patch.object(cli.orchestrator_kit, 'install', return_value=self.root/'kit'):
            cli.orchestrator_config(self.root, {'XDG_CONFIG_HOME': ''}, overrides, False, self.root/'project', 'example')
        self.assertEqual(overrides.get('default_agent'), 'orchestrator')


if __name__ == '__main__':
    unittest.main()
