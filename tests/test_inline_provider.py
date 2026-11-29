import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gateway_cli import cli


class InlineProviderTests(unittest.TestCase):
    def test_launch_is_process_local_even_without_orchestrator_or_on_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root/'gateway'
            shared = root/'xdg/opencode/opencode.jsonc'
            shared.parent.mkdir(parents=True)
            original = b'{ // original OpenCode config\n "providers": {"other": {}}\n}\n'
            shared.write_bytes(original)
            state = home/'harnesses/opencode.json'
            inline = {'custom': True, 'providers': {'other': {'name': 'Custom'}, 'axurion': {'extra': 1, 'models': {'astra-coding': {'body': {'other': True}}}}}}
            config = {'base_url': 'https://example.org/v1', 'model': 'astra-coding', 'effort': 'high', 'storage': 'env'}
            with patch.dict(os.environ, {'XDG_CONFIG_HOME': str(root/'xdg'), 'OPENCODE_CONFIG_CONTENT': json.dumps(inline)}, clear=True), \
                 patch.object(cli, 'config', return_value=config), patch.object(cli, 'get_key', return_value='secret'), \
                 patch.object(cli.updater, 'background'), patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/axurion-opencode'), \
                 patch.object(cli.HARNESSES['opencode'], 'configured', side_effect=AssertionError('configured called')), \
                 patch.object(cli.HARNESSES['opencode'], 'sync', side_effect=AssertionError('sync called')), \
                 patch.object(cli.sys.stdin, 'isatty', return_value=False), \
                 patch.object(cli, 'request', return_value=({'data': [{'id': 'astra-coding'}, {'id': 'axurion-flash'}]}, 1)) as request, \
                 patch.object(cli.orchestrator_kit, 'install', side_effect=OSError('offline')), \
                 patch.object(cli.subprocess, 'call', return_value=0) as call:
                for args in [(), ('--no-orchestrator',), ('continue',), ('resume', 'abc')]:
                    with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                        self.assertEqual(cli.main(['--home', str(home), *args]), 0)
                        env = call.call_args.kwargs['env']
                        result = json.loads(env['OPENCODE_CONFIG_CONTENT'])
                        provider = result['providers']['axurion']
                        self.assertEqual(provider['settings'], {'baseURL': config['base_url'], 'apiKey': '{env:AXURION_API_KEY}'})
                        self.assertEqual(set(provider['models']), {'astra-coding', 'axurion-flash'})
                        self.assertTrue(provider['models']['astra-coding']['body']['other'])
                        self.assertEqual(provider['extra'], 1)
                        self.assertEqual(result['providers']['other'], {'name': 'Custom'})
                        self.assertEqual(env['AXURION_API_KEY'], 'secret')
                        if args[:1] in [('continue',), ('resume',)]:
                            self.assertNotIn('model', result)
                        self.assertEqual(shared.read_bytes(), original)
                        self.assertFalse(state.exists())
                self.assertTrue(all(c.args[2] == '/models' and len(c.args) == 3 for c in request.call_args_list))

    def test_non_object_inline_provider_parts_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {'base_url': 'https://example.org/v1', 'model': 'astra-coding', 'effort': 'high', 'storage': 'env'}
            cases = [{'providers': []}, {'providers': {'axurion': None}},
                     {'providers': {'axurion': {'models': []}}},
                     {'providers': {'axurion': {'models': {'astra-coding': None}}}},
                     {'providers': {'axurion': {'models': {'astra-coding': {'body': []}}}}}]
            with patch.dict(os.environ, {}, clear=True), patch.object(cli, 'config', return_value=config), \
                 patch.object(cli, 'get_key', return_value='secret'), patch.object(cli.updater, 'background'), \
                 patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/axurion-opencode'), \
                 patch.object(cli, 'request', return_value=({'data': [{'id': 'astra-coding'}]}, 1)), \
                 patch.object(cli.subprocess, 'call', return_value=0) as call:
                for inline in cases:
                    with self.subTest(inline=inline), contextlib.redirect_stderr(io.StringIO()) as err:
                        os.environ['OPENCODE_CONFIG_CONTENT'] = json.dumps(inline)
                        self.assertEqual(cli.main(['--home', tmp, '--no-orchestrator']), 0)
                        result = json.loads(call.call_args.kwargs['env']['OPENCODE_CONFIG_CONTENT'])
                        if inline == cases[-1]:
                            self.assertEqual(result['providers']['axurion']['models']['astra-coding']['body'], [])
                        else:
                            self.assertEqual(result['providers'], inline['providers'])
                        self.assertIn('Aviso:', err.getvalue())

    def test_catalogue_failure_warns_and_still_launches(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {'base_url': 'https://example.org/v1', 'model': 'astra-coding', 'effort': 'high', 'storage': 'env'}
            with patch.dict(os.environ, {}, clear=True), patch.object(cli, 'config', return_value=config), \
                 patch.object(cli, 'get_key', return_value='secret'), patch.object(cli.updater, 'background'), \
                 patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/axurion-opencode'), \
                 patch.object(cli, 'request', side_effect=cli.CLIError('offline')), \
                 patch.object(cli.subprocess, 'call', return_value=0) as call, contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main(['--home', tmp, '--no-orchestrator']), 0)
                self.assertIn('provider Axurion indisponível', err.getvalue())
                self.assertEqual(call.call_args.args[0], ['/bin/axurion-opencode', '--standalone'])

    def test_original_opencode_keeps_legacy_integration(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {'base_url': 'https://example.org/v1', 'model': 'astra-coding', 'effort': 'high', 'storage': 'env'}
            with patch.dict(os.environ, {}, clear=True), patch.object(cli, 'config', return_value=config), \
                 patch.object(cli, 'get_key', return_value='secret'), patch.object(cli.updater, 'background'), \
                 patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/opencode'), \
                 patch.object(cli.HARNESSES['opencode'], 'configured', return_value=True) as configured, \
                 patch.object(cli, 'request') as request, patch.object(cli.subprocess, 'call', return_value=0):
                self.assertEqual(cli.main(['--home', tmp, 'opencode']), 0)
                configured.assert_called_once()
                request.assert_not_called()
