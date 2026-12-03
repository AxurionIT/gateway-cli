import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from gateway_cli import cli


class PluginDispatchTests(unittest.TestCase):
    def test_passthrough_preserves_arguments_and_status(self):
        for action in ('add', 'list', 'check', 'update', 'remove'):
            with self.subTest(action=action), \
                 patch.dict(os.environ, {'AXURION_API_KEY': 'inherited-key', 'OPENCODE_PASSWORD': 'password', 'OTHER': 'value'}, clear=True), \
                 patch('gateway_cli.cli.HARNESSES') as harnesses, \
                 patch('gateway_cli.cli.subprocess.call', return_value=37) as run, \
                 patch('gateway_cli.cli.updater.background', side_effect=AssertionError('updater called')), \
                 patch('gateway_cli.cli.config', side_effect=AssertionError('config read')):
                harnesses['opencode'].detect.return_value = '/bin/axurion-opencode'
                args = ['plugin', action, '--model', 'a b', '--', '--standalone', '']
                self.assertEqual(cli.main(args), 37)
                run.assert_called_once_with(['/bin/axurion-opencode', *args], env={'OPENCODE_PASSWORD': 'password', 'OTHER': 'value'})
                self.assertEqual(os.environ['AXURION_API_KEY'], 'inherited-key')

    def test_detect_prefers_fork(self):
        with patch.dict(os.environ, {'OPENCODE_PASSWORD': 'password'}, clear=True), \
             patch('shutil.which', side_effect=lambda name: {'axurion-opencode': '/fork', 'opencode': '/official'}.get(name)), \
             patch('gateway_cli.cli.subprocess.call', return_value=0) as run:
            self.assertEqual(cli.main(['plugin', 'list']), 0)
            run.assert_called_once_with(['/fork', 'plugin', 'list'])

    def test_original_requires_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cli, 'launcher_bin', return_value=Path(temp)), \
             patch.dict(os.environ, {'AXURION_API_KEY': 'inherited-key', 'OPENCODE_PASSWORD': 'password'}, clear=True), \
             patch('shutil.which', side_effect=lambda name: '/official' if name == 'opencode' else None), \
             patch('sys.stdin.isatty', return_value=True), patch('builtins.input', return_value='s'), \
             patch('gateway_cli.cli.subprocess.call', return_value=0) as run:
            self.assertEqual(cli.main(['plugin', 'list']), 0)
            run.assert_called_once_with(['/official', 'plugin', 'list'], env={'OPENCODE_PASSWORD': 'password'})

    def test_global_prefix_and_negative_status(self):
        with patch.dict(os.environ, {'AXURION_API_KEY': 'inherited-key', 'OPENCODE_PASSWORD': 'password'}, clear=True), \
             patch('gateway_cli.cli.HARNESSES') as harnesses, \
             patch('gateway_cli.cli.subprocess.call', return_value=-15) as run:
            harnesses['opencode'].detect.return_value = '/fork'
            args = ['--home=/somewhere', '--model', 'example', '--effort=high', '--yolo',
                    'plugin', '--unknown', '--', '--help']
            self.assertEqual(cli.main(args), 143)
            run.assert_called_once_with(['/fork', 'plugin', '--unknown', '--', '--help'], env={'OPENCODE_PASSWORD': 'password'})

    def test_missing_executable(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cli, 'launcher_bin', return_value=Path(temp)), patch('gateway_cli.cli.HARNESSES') as harnesses, patch('shutil.which', return_value=None):
            harnesses['opencode'].detect.return_value = None
            self.assertEqual(cli.main(['plugin', 'list']), 1)

    @unittest.skipIf(os.name == 'nt', 'POSIX executable fixture; Windows process behavior requires native validation')
    def test_real_process_arguments_streams_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake = root / 'axurion-opencode'
            fake.write_text('#!' + sys.executable + '\nimport json, os, sys\nprint(json.dumps([sys.argv[1:], "AXURION_API_KEY" in os.environ, os.environ.get("OPENCODE_PASSWORD")]))\nprint("upstream stderr", file=sys.stderr)\nsys.exit(int(sys.argv[-1]))\n', encoding='utf-8')
            fake.chmod(0o755)
            env = os.environ.copy()
            env.update(PATH=str(root), AXURION_HOME=str(root / 'unused'), OPENCODE_PASSWORD='password')
            for key in (None, 'inherited-key'):
                for code in (0, 7, 42):
                    with self.subTest(key_present=key is not None, code=code):
                        if key is None:
                            env.pop('AXURION_API_KEY', None)
                        else:
                            env['AXURION_API_KEY'] = key
                        args = ['plugin', 'add', '--model', 'a b', '--', str(code)]
                        result = subprocess.run([sys.executable, '-m', 'gateway_cli', *args], env=env,
                                                text=True, capture_output=True)
                        self.assertEqual(result.returncode, code, result.stderr)
                        self.assertEqual(json.loads(result.stdout), [args, False, 'password'])
                        self.assertEqual(result.stderr, 'upstream stderr\n')
                        self.assertFalse((root / 'unused').exists())


    @unittest.skipIf(os.name == 'nt', 'POSIX signal and executable fixture')
    def test_real_global_prefix_and_signal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake = root / 'axurion-opencode'
            fake.write_text('#!' + sys.executable + '\nimport json, os, signal, sys\nprint(json.dumps(sys.argv[1:]), flush=True)\nif "signal" in sys.argv: os.kill(os.getpid(), signal.SIGTERM)\nsys.exit(7)\n', encoding='utf-8')
            fake.chmod(0o755)
            env = os.environ.copy()
            env.update(PATH=str(root) + os.pathsep + env.get('PATH', ''), AXURION_HOME=str(root / 'unused'))
            for option in ('--help', '--unknown'):
                result = subprocess.run([sys.executable, '-m', 'gateway_cli', '--home', str(root / 'home'),
                                         'plugin', option], env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 7, result.stderr)
                self.assertEqual(json.loads(result.stdout), ['plugin', option])
                self.assertEqual(result.stderr, '')
            result = subprocess.run([sys.executable, '-m', 'gateway_cli', 'plugin', 'signal'],
                                    env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 143, result.stderr)
            self.assertEqual(json.loads(result.stdout), ['plugin', 'signal'])
            self.assertFalse((root / 'home').exists())


if __name__ == '__main__':
    unittest.main()
