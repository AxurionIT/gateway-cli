import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from gateway_cli import cli


class LocalCommandRegressionTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'POSIX shell profile')
    def test_invalid_utf8_profile_does_not_abort_install_or_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile = root / '.zshrc'
            original = b'# a\xe7\xe3o\n'
            profile.write_bytes(original)
            archive = root / 'source.pyz'
            with zipfile.ZipFile(archive, 'w') as package:
                for name in ('__main__.py', 'gateway_cli/cli.py', 'gateway_cli/__init__.py'):
                    package.writestr(name, '# fixture')
            stderr = io.StringIO()
            with patch.dict(os.environ, {'HOME': str(root), 'SHELL': '/bin/zsh'}), \
                 patch.object(cli, 'archive_path', return_value=archive), \
                 patch.object(cli, 'launcher_bin', return_value=root / 'bin'), \
                 patch.object(cli, 'detect_opencode', return_value=None), \
                 patch.object(cli.updater, 'background'), \
                 patch.object(cli.opencode_install, 'install', return_value=(root / 'bin' / 'axurion-opencode', 'v1')) as install, \
                 patch.object(cli, 'setup') as setup, \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
                result = cli.main(['--home', str(root / 'app'), 'install', '--setup'])
            self.assertEqual(result, 0, stderr.getvalue())
            self.assertIn('Aviso:', stderr.getvalue())
            self.assertEqual(profile.read_bytes(), original)
            self.assertTrue((root / 'bin' / 'axurion').is_file())
            install.assert_called_once()
            setup.assert_called_once()

    def test_doctor_does_not_start_background_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / 'app'
            with patch.dict(os.environ, {'HOME': str(root)}, clear=True), \
                 patch.object(cli, 'keyring_backend', return_value=None), \
                 patch.object(cli, 'detect_opencode', return_value=None), \
                 patch.object(cli.updater.subprocess, 'Popen', side_effect=AssertionError('unexpected updater process')) as spawn, \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                result = cli.main(['--home', str(home), 'doctor', 'opencode'])
            self.assertEqual(result, 0)
            spawn.assert_not_called()
            self.assertFalse((home / 'update.json').exists())
