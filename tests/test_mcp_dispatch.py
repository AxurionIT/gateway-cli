import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from gateway_cli import cli


class MCPDispatchTests(unittest.TestCase):
    def test_shared_offset_and_passthrough(self):
        cases = [
            (['--home', '/unused', 'mcp', 'list'], ['mcp', 'list']),
            (['mcp', 'add', 'nome', '--url', 'https://example.test/a b', '--', 'header=valor'],
             ['mcp', 'add', 'nome', '--url', 'https://example.test/a b', '--', 'header=valor']),
            (['--home=/unused', '--model', 'x', '--effort=high', '--yolo', 'mcp', '--help'], ['mcp', '--help']),
            (['--no-orchestrator', 'mcp', 'list'], ['mcp', 'list']),
            (['--no-orchestrator', 'plugin', '--help'], ['plugin', '--help']),
            (['--home', '/unused', 'plugin', '--unknown', '--', 'a b'], ['plugin', '--unknown', '--', 'a b']),
        ]
        for args, expected in cases:
            with self.subTest(args=args), \
                 patch.dict(os.environ, {'AXURION_API_KEY': 'inherited-key', 'OPENCODE_PASSWORD': 'password', 'OTHER': 'value'}, clear=True), \
                 patch('gateway_cli.cli.HARNESSES') as harnesses, \
                 patch('gateway_cli.cli.subprocess.call', return_value=42) as run, \
                 patch('gateway_cli.cli.updater.background', side_effect=AssertionError('update')), \
                 patch('gateway_cli.cli.config', side_effect=AssertionError('setup')):
                harnesses['opencode'].detect.return_value = '/fork'
                self.assertEqual(cli.main(args), 42)
                run.assert_called_once_with(['/fork', *expected], env={'OPENCODE_PASSWORD': 'password', 'OTHER': 'value'})
                self.assertEqual(os.environ['AXURION_API_KEY'], 'inherited-key')

    def test_invalid_prefix_is_rejected_before_dispatch(self):
        with patch('gateway_cli.cli.HARNESSES') as harnesses, self.assertRaises(SystemExit) as error:
            cli.main(['--effort', 'invalid', 'mcp', 'list'])
        self.assertEqual(error.exception.code, 2)
        harnesses['opencode'].detect.assert_not_called()

    def test_explicit_original_and_signal_status(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cli, 'launcher_bin', return_value=Path(temp)), \
             patch.dict(os.environ, {'OPENCODE_PASSWORD': 'password'}, clear=True), \
             patch('shutil.which', side_effect=lambda name: '/official' if name == 'opencode' else None), \
             patch('sys.stdin.isatty', return_value=True), patch('builtins.input', return_value='s'), \
             patch('gateway_cli.cli.subprocess.call', return_value=-15) as run:
            self.assertEqual(cli.main(['mcp', 'auth']), 143)
            run.assert_called_once_with(['/official', 'mcp', 'auth'])

    @unittest.skipIf(os.name == 'nt', 'POSIX executable and signal fixture')
    def test_real_process_without_setup_or_inherited_key(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake = root / 'axurion-opencode'
            fake.write_text('#!' + sys.executable + '\nimport json, os, signal, sys\n'
                            'print(json.dumps([sys.argv[1:], "AXURION_API_KEY" in os.environ, os.environ.get("OPENCODE_PASSWORD")]), flush=True)\n'
                            'print("native stderr", file=sys.stderr, flush=True)\n'
                            'if sys.argv[-1] == "signal": os.kill(os.getpid(), signal.SIGTERM)\n'
                            'sys.exit(int(sys.argv[-1]))\n', encoding='utf-8')
            fake.chmod(0o755)
            env = os.environ.copy()
            env.update(PATH=str(root), AXURION_HOME=str(root / 'unused'), OPENCODE_PASSWORD='password')
            for key in (None, 'inherited-key'):
                for code in (0, 7, 42, 'signal'):
                    with self.subTest(key_present=key is not None, code=code):
                        if key is None:
                            env.pop('AXURION_API_KEY', None)
                        else:
                            env['AXURION_API_KEY'] = key
                        args = ['mcp', 'add', 'nome', '--url', 'https://example.test/a b', '--', str(code)]
                        result = subprocess.run([sys.executable, '-m', 'gateway_cli', '--home', str(root / 'home'), *args],
                                                env=env, text=True, capture_output=True)
                        self.assertEqual(result.returncode, 143 if code == 'signal' else code, result.stderr)
                        self.assertEqual(json.loads(result.stdout), [args, False, 'password'])
                        self.assertEqual(result.stderr, 'native stderr\n')
                        self.assertFalse((root / 'home').exists())
                        self.assertFalse((root / 'unused').exists())


if __name__ == '__main__':
    unittest.main()
