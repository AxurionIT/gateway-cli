import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gateway_cli import cli
from gateway_cli.harnesses import HARNESSES
from gateway_cli.harnesses.managed import read_json


class OfficialOpenCodeSetup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / 'axurion'
        self.adapter = HARNESSES['opencode']
        self.args = argparse.Namespace(url=None, model=None, effort=None, storage='file')
        self.catalogue = {'data': [{'id': 'astra-coding'}, {'id': 'other'}]}
        for p in (patch.dict(os.environ, XDG_CONFIG_HOME=folder.name, AXURION_API_KEY='',
                             CODEX_HOME=str(Path(folder.name)/'codex'), AXURION_NO_UPDATE_CHECK='1'),
                  patch.object(cli, 'detect_opencode', return_value='/bin/opencode'),
                  patch.object(cli, 'request', return_value=(self.catalogue, 1)),
                  patch.object(cli, 'secret_prompt', return_value='fake-secret'),
                  patch('sys.stdin.isatty', return_value=True),
                  patch('builtins.input', return_value='https://example.test/v1')):
            p.start()
            self.addCleanup(p.stop)

    def test_setup_and_launch(self):
        for version, section in [('1.19.5','provider'), ('opencode v2.6.5','providers')]:
            with self.subTest(version=version), patch('subprocess.run') as probe, \
                    patch.object(cli.opencode_auth, 'sync') as native:
                probe.return_value.returncode = 0
                probe.return_value.stdout = version
                with patch('builtins.input', return_value='https://example.test/v1') as prompt:
                    cli.setup(self.home, self.args)
                    expected = (1,19,5) if section == 'provider' else (2,6,5)
                    native.assert_called_once_with(self.home, '/bin/opencode', expected, 'fake-secret', cli.atomic)
                    self.assertEqual(prompt.call_count, 1 if section == 'provider' else 2)
                path = self.adapter.path()
                self.assertNotIn('fake-secret', path.read_text())
                provider = read_json(path)[section]['axurion']
                self.assertIn('astra-coding', provider['models'])
                self.assertTrue(self.adapter.configured(self.home))
                with patch('subprocess.call', return_value=0) as launch:
                    self.assertEqual(cli.main(['--home', str(self.home)]), 0)
                    self.assertEqual(launch.call_args.args[0], ['/bin/opencode'])
                    env = launch.call_args.kwargs['env']
                    self.assertEqual(env['AXURION_API_KEY'], 'fake-secret')
                    self.assertEqual(json.loads(env['OPENCODE_CONFIG_CONTENT'])['model'], 'axurion/astra-coding')

    def test_migrate_v2_to_v1_preserves_jsonc_and_subscriptions(self):
        path = self.adapter.path().with_suffix('.jsonc')
        path.parent.mkdir(parents=True)
        path.write_text('{// keep\n"providers":{"other":{}},"provider":{"existing":{}}}')
        with patch.object(self.adapter, 'version', side_effect=[(2,6,5), (1,19,5)]), \
                patch.object(cli.opencode_auth, 'sync'):
            cli.setup(self.home, self.args)
            cli.setup(self.home, self.args)
        doc = read_json(path)
        self.assertEqual(doc['providers'], {'other': {}})
        self.assertIn('existing', doc['provider'])
        self.assertIn('// keep', path.read_text())
        self.adapter.uninstall(self.home, cli.atomic)
        self.assertEqual(read_json(path)['provider'], {'existing': {}})

    def test_empty_catalogue_never_replaces_old_credentials(self):
        self.catalogue['data'].clear()
        cli.store_key(self.home, 'file', 'original')
        with self.assertRaisesRegex(cli.CLIError, 'Catálogo vazio'):
            cli.setup(self.home, self.args)
        self.assertEqual(cli.get_key(self.home, {'storage':'file'}), 'original')
        self.assertFalse(self.adapter.path().exists())
