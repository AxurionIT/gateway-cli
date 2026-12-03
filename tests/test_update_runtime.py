import io
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch
import zipfile

from gateway_cli import cli


def archive(version):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as z:
        z.writestr('__main__.py', '')
        z.writestr('gateway_cli/cli.py', '')
        z.writestr('gateway_cli/__init__.py', f"__version__ = '{version}'")
    return data.getvalue()


class UpdateRuntimeTests(unittest.TestCase):
    def test_local_update_keeps_existing_launcher_interpreter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / 'home'
            old = root / 'old.pyz'
            new = root / 'new.pyz'
            old.write_bytes(archive('1.0.0'))
            new.write_bytes(archive('2.0.0'))
            with patch.object(cli, 'launcher_bin', return_value=root / 'bin'):
                with patch.object(cli.sys, 'executable', '/installed/venv/bin/python'):
                    _, launcher = cli.install_archive(home, old)
                with patch.object(cli.sys, 'executable', '/other/python'):
                    self.assertEqual(cli.main(['--home', str(home), 'update', str(new)]), 0)
                self.assertIn('/installed/venv/bin/python', launcher.read_text())
                self.assertNotIn('/other/python', launcher.read_text())
                with patch.object(cli.sys, 'executable', '/third/python'):
                    self.assertEqual(cli.main(['--home', str(home), 'update', '--rollback']), 0)
                self.assertEqual((home / 'gateway-cli.pyz').read_bytes(), old.read_bytes())
                self.assertIn('/installed/venv/bin/python', launcher.read_text())

    @unittest.skipIf(cli.os.name == 'nt', 'POSIX shell quoting')
    def test_update_matches_quoted_launcher_with_apostrophe_in_home(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "user's home"
            package = root / 'package.pyz'
            package.write_bytes(archive('1.0.0'))
            with patch.object(cli, 'launcher_bin', return_value=root / 'bin'):
                _, launcher = cli.install_archive(home, package)
                original = launcher.read_bytes()
                self.assertEqual(cli.main(['--home', str(home), 'update', str(package)]), 0)
                self.assertEqual(launcher.read_bytes(), original)

    def test_refresh_updates_managed_profile_interpreter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / 'home'
            codex = root / 'codex'
            package = root / 'package.pyz'
            package.write_bytes(archive('1.0.0'))
            config = {'base_url': 'https://example.com/v1', 'model': 'test', 'effort': 'high', 'storage': 'env'}
            with patch.object(cli, 'launcher_bin', return_value=root / 'bin'), patch.object(cli, 'codex_home', return_value=codex), patch.dict(os.environ, {'HOME': str(root)}), patch.object(cli, 'register_windows_path'):
                cli.save_config(home, config)
                with patch.object(cli.sys, 'executable', '/old/python'):
                    cli.write_profile(home, config)
                with patch.object(cli.sys, 'executable', '/new/python'), patch.object(cli, 'archive_path', return_value=package):
                    self.assertEqual(cli.main(['--home', str(home), 'install', '--refresh-launcher', '--offline']), 0)
                profile = tomllib.loads((codex / 'axurion.config.toml').read_text())
                self.assertEqual(profile['model_providers'][cli.PROVIDER]['auth']['command'], '/new/python')

    def test_direct_install_keeps_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); home = root / 'home'; package = root / 'package.pyz'
            package.write_bytes(archive('1.0.0'))
            with patch.object(cli, 'launcher_bin', return_value=root / 'bin'), patch.dict(os.environ, {'HOME': str(root)}), patch.object(cli, 'register_windows_path'):
                with patch.object(cli.sys, 'executable', '/installed/venv/python'):
                    _, launcher = cli.install_archive(home, package)
                with patch.object(cli.sys, 'executable', '/global/python'), patch.object(cli, 'archive_path', return_value=package):
                    self.assertEqual(cli.main(['--home', str(home), 'install', '--offline']), 0)
                self.assertIn('/installed/venv/python', launcher.read_text())

    def test_locked_target_preserves_older_rollback_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / 'home'
            home.mkdir()
            target = home / 'gateway-cli.pyz'
            backup = home / 'gateway-cli.pyz.bak'
            current = archive('2.0.0')
            previous = archive('1.0.0')
            target.write_bytes(current)
            backup.write_bytes(previous)
            package = root / 'new.pyz'
            package.write_bytes(archive('3.0.0'))
            real_atomic = cli.atomic

            def locked_target(path, data, *args, **kwargs):
                if path == target.resolve():
                    raise PermissionError('target locked')
                return real_atomic(path, data, *args, **kwargs)

            with patch.object(cli, 'launcher_bin', return_value=root / 'bin'), patch.object(cli, 'atomic', side_effect=locked_target):
                self.assertEqual(cli.main(['--home', str(home), 'update', str(package)]), 1)
            self.assertEqual(target.read_bytes(), current)
            self.assertEqual(backup.read_bytes(), previous)

    def test_failure_does_not_destroy_rollback_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / 'home'
            home.mkdir()
            current = archive('2.0.0')
            previous = archive('1.0.0')
            (home / 'gateway-cli.pyz').write_bytes(current)
            (home / 'gateway-cli.pyz.bak').write_bytes(previous)
            with patch.object(cli, 'install_archive', side_effect=OSError('failure')):
                self.assertEqual(cli.main(['--home', str(home), 'update', '--rollback']), 1)
            self.assertEqual((home / 'gateway-cli.pyz').read_bytes(), current)
            self.assertEqual((home / 'gateway-cli.pyz.bak').read_bytes(), previous)
