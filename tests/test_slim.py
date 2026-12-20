import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gateway_cli import cli, slim
from gateway_cli.core.model_registry import parse_catalogue
from gateway_cli.harnesses.managed import read_json


class SlimTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / 'axurion'
        self.adapter = cli.HARNESSES['opencode']
        env = patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name, OPENCODE_CONFIG_DIR='',
                         AXURION_API_KEY='test-secret', AXURION_NO_UPDATE_CHECK='1')
        env.start()
        self.addCleanup(env.stop)
        self.cfg = {'base_url': 'https://example.test/v1', 'storage': 'env',
                    'model': 'astra-coding', 'effort': 'medium'}
        cli.save_config(self.home, self.cfg)
        self.models = parse_catalogue({'data': [{'id': 'astra-coding'}, {'id': 'astra-flash'}]})
        self.adapter.sync(self.home, self.cfg, self.models, cli.atomic)
        self.host = self.adapter.path()
        self.path = slim.settings_path(self.host.parent)

    def run_cli(self, *args):
        with patch.object(cli, 'detect_opencode', return_value='/bin/opencode'), \
             patch.object(self.adapter, 'version', return_value=(2,6,5)):
            return cli.main(['--home',str(self.home),'slim',*args])

    def register(self, package):
        doc = read_json(self.host)
        doc['plugins'] = ['another-plugin', package]
        self.host.write_text(json.dumps(doc))

    def test_fresh_install_with_consent(self):
        def install(args, env, timeout):
            self.assertEqual(args, ['/bin/opencode','plugin','add',slim.PACKAGE])
            self.assertNotIn('AXURION_API_KEY', env)
            self.register(args[-1])
            return subprocess.CompletedProcess(args, 0)
        with patch('sys.stdin.isatty', return_value=True), patch('builtins.input', return_value='s'), \
             patch('subprocess.run', side_effect=install) as run:
            slim.offer_after_setup('/bin/opencode', (2,4,3), self.adapter, self.cfg, cli.atomic)
            run.assert_called_once()
        doc = read_json(self.path)
        self.assertEqual(doc['preset'], 'axurion')
        self.assertEqual(set(doc['presets']['axurion']),set(slim.ROLES))
        self.assertEqual(doc['presets']['axurion']['fixer']['model'], 'axurion/astra-coding')
        self.assertEqual(doc['presets']['axurion']['explorer']['model'], 'axurion/astra-flash')
        self.assertNotIn('test-secret', self.path.read_text())
        self.assertTrue(self.adapter.configured(self.home))

    def test_axurion_lineup_and_explicit_override(self):
        available = {'astra-coding', 'astra-flash', 'axurion-coding'}
        result = slim.prepare('{}', available, 'astra-flash', {})
        agents = json.loads(result)['presets']['axurion']
        self.assertEqual({role: spec['model'] for role, spec in agents.items()}, {
            'orchestrator': 'axurion/astra-coding',
            'fixer': 'axurion/axurion-coding',
            'oracle': 'axurion/astra-coding',
            'explorer': 'axurion/astra-flash',
            'designer': 'axurion/astra-coding',
        })
        changed = slim.prepare(result, available, 'astra-flash', {'designer': 'astra-flash'})
        self.assertEqual(json.loads(changed)['presets']['axurion']['designer']['model'], 'axurion/astra-flash')

    def test_configure_existing_without_reinstall(self):
        self.register(slim.PLUGIN)
        path = self.path.with_suffix('.jsonc')
        path.write_text('''{// keep
          "preset":"openai",
          "presets":{"openai":{},"opencode-go":{},"axurion":{
            "fixer":{"variant":"low","skills":[],"model":"axurion/astra-coding"}
          }},
        }''')
        with patch('subprocess.run') as run:
            self.assertEqual(self.run_cli('--orchestrator','astra-coding','--fixer','axurion/astra-flash'),0)
            first = path.read_bytes()
            self.assertEqual(self.run_cli(),0)
            self.assertEqual(path.read_bytes(), first)
            run.assert_not_called()
        self.assertIn('// keep', path.read_text())
        doc = read_json(path)
        self.assertEqual(doc['preset'],'axurion')
        self.assertEqual(set(doc['presets']),{'openai','opencode-go','axurion'})
        self.assertEqual(doc['presets']['axurion']['fixer'],
                         {'variant':'low','skills':[],'model':'axurion/astra-flash'})
        self.assertEqual(len(list(path.parent.glob('*.bak'))),1)

    def test_invalid_model_does_not_install_or_write(self):
        with patch('subprocess.run') as run:
            self.assertEqual(self.run_cli('--fixer','unknown'),1)
            run.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_offer_is_optional_and_failure_does_not_break_setup(self):
        with patch('sys.stdin.isatty',return_value=True), patch('builtins.input',side_effect=['','s']) as prompt, \
             patch('subprocess.run',side_effect=OSError('offline')) as run:
            for version in [(1,19,5),(2,4,2),(2,4,3),(2,6,5)]:
                slim.offer_after_setup('opencode',version,self.adapter,self.cfg,cli.atomic)
            self.assertEqual(prompt.call_count,2)
            run.assert_called_once()
        self.assertFalse(self.path.exists())
        self.assertTrue(self.adapter.configured(self.home))
