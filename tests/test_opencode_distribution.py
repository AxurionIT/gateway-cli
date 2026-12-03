import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from gateway_cli import cli, opencode_install
from gateway_cli.harnesses import HARNESSES


class DistributionTests(unittest.TestCase):
    def test_discovery_does_not_silently_select_original(self):
        adapter = HARNESSES['opencode']
        with patch('gateway_cli.harnesses.adapters.shutil.which', side_effect=lambda name: {'axurion-opencode': '/bin/axurion-opencode', 'opencode': '/bin/opencode'}.get(name)):
            self.assertEqual(adapter.detect(), '/bin/axurion-opencode')
        with patch('gateway_cli.harnesses.adapters.shutil.which', side_effect=lambda name: '/bin/opencode' if name == 'opencode' else None):
            self.assertIsNone(adapter.detect())

    def test_managed_fork_found_without_path(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            binary = home / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
            binary.touch()
            with patch.object(cli, 'launcher_bin', return_value=home), patch.object(HARNESSES['opencode'], 'detect', return_value=None):
                self.assertEqual(cli.detect_opencode(home), str(binary))

    def test_install_default_installs_fork_even_when_original_exists(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'install_archive', return_value=(Path(directory)/'cli.pyz', Path(directory)/'axurion')), patch.object(cli, 'launcher_bin', return_value=Path(directory)), patch.object(cli, 'register_posix_path'), patch.object(cli.updater, 'background'), patch.object(HARNESSES['opencode'], 'detect', return_value=None), patch.object(cli.opencode_install, 'install', return_value=(Path(directory)/'axurion-opencode', 'axurion-v2.4.3')) as install:
            self.assertEqual(cli.main(['--home', directory, 'install']), 0)
            install.assert_called_once()

    def test_install_failure_is_not_reported_as_success(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'install_archive', return_value=(Path(directory)/'cli.pyz', Path(directory)/'axurion')), patch.object(cli, 'launcher_bin', return_value=Path(directory)), patch.object(cli, 'register_posix_path'), patch.object(cli.updater, 'background'), patch.object(HARNESSES['opencode'], 'detect', return_value=None), patch.object(cli.opencode_install, 'install', side_effect=ValueError('download falhou')):
            self.assertEqual(cli.main(['--home', directory, 'install']), 1)

    def test_offline_install_does_not_download_fork(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'install_archive', return_value=(Path(directory)/'cli.pyz', Path(directory)/'axurion')), patch.object(cli, 'launcher_bin', return_value=Path(directory)), patch.object(cli, 'register_posix_path'), patch.object(cli.updater, 'background'), patch.object(HARNESSES['opencode'], 'detect', return_value=None), patch.object(cli.opencode_install, 'install') as install:
            self.assertEqual(cli.main(['--home', directory, 'install', '--offline']), 0)
            install.assert_not_called()

    def test_both_launch_paths_preserve_gateway_environment(self):
        config = {'base_url': 'https://example.com/v1', 'model': 'astra-coding', 'effort': 'high', 'storage': 'env', 'default_harness': 'opencode'}
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'config', return_value=config), patch.object(cli, 'get_key', return_value='test-key'), patch.object(cli.updater, 'background'), patch.object(cli, 'request', return_value=({'data': [{'id': 'astra-coding'}]}, 0)), patch.object(cli, 'orchestrator_config'), patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/axurion-opencode'), patch.object(cli.HARNESSES['opencode'], 'configured', return_value=True), patch.object(cli.subprocess, 'call', return_value=0) as call:
            for args in ([], ['opencode']):
                self.assertEqual(cli.main(['--home', directory, *args]), 0)
                self.assertEqual(call.call_args.args[0][:2], ['/bin/axurion-opencode', '--standalone'])
                env = call.call_args.kwargs['env']
                self.assertEqual(env['AXURION_API_KEY'], 'test-key')
                self.assertEqual(env['OPENCODE_DISABLE_AUTOUPDATE'], '1')
                self.assertEqual(json.loads(env['OPENCODE_CONFIG_CONTENT'])['model'], 'axurion/astra-coding')

    def test_harnesses_reports_managed_fork_outside_path(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / ('axurion-opencode.exe' if os.name == 'nt' else 'axurion-opencode')
            binary.touch()
            with patch.object(cli, 'launcher_bin', return_value=Path(directory)), patch.object(HARNESSES['opencode'], 'detect', return_value=None), patch.object(cli.updater, 'background'), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.main(['--home', directory, 'harnesses']), 0)
                self.assertIn(str(binary), output.getvalue())

    def test_corrupt_tar_reports_retry(self):
        import tarfile
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'install_archive', return_value=(Path(directory)/'cli.pyz', Path(directory)/'axurion')), patch.object(cli, 'launcher_bin', return_value=Path(directory)), patch.object(cli, 'register_posix_path'), patch.object(cli.updater, 'background'), patch.object(HARNESSES['opencode'], 'detect', return_value=None), patch.object(cli.opencode_install, 'install', side_effect=tarfile.ReadError('bad archive')), contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(cli.main(['--home', directory, 'install']), 1)
            self.assertIn('axurion install-opencode', error.getvalue())

    def test_offline_install_does_not_start_updater(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'install_archive', return_value=(Path(directory)/'cli.pyz', Path(directory)/'axurion')), patch.object(cli, 'launcher_bin', return_value=Path(directory)), patch.object(cli, 'register_posix_path'), patch.object(cli.updater, 'background') as updater, patch.object(HARNESSES['opencode'], 'detect', return_value=None):
            self.assertEqual(cli.main(['--home', directory, 'install', '--offline']), 0)
            updater.assert_not_called()

    def test_offline_setup_never_requests_catalogue(self):
        import argparse
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'write_profile', return_value='profile'), patch.object(cli, 'save_config'), patch('sys.stdin.isatty', return_value=True), patch('builtins.input', side_effect=['', '']), patch.object(cli, 'request', side_effect=AssertionError('network')) as request, patch.object(cli, 'detect_opencode', return_value=None):
            cli.setup(Path(directory), argparse.Namespace(url=None, model=None, effort=None, storage='env', offline=True))
            request.assert_not_called()

    def test_noninteractive_never_runs_original(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'launcher_bin', return_value=Path(directory)), patch('shutil.which', side_effect=lambda name: '/official' if name == 'opencode' else None), patch('sys.stdin.isatty', return_value=False), patch.object(cli.subprocess, 'call') as call:
            self.assertEqual(cli.main(['plugin', 'list']), 1)
            call.assert_not_called()

    def test_release_installer_checks_checksum_and_preserves_modified_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = io.BytesIO()
            binary = b'#!/bin/sh\necho opencode v2.4.2\n'
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('opencode', binary)
                z.writestr('LICENSE', 'MIT')
            data = archive.getvalue()
            name = 'axurion-opencode-darwin-arm64.zip'
            release = {'tag_name': 'axurion-v2.4.2', 'assets': [{'name': name}, {'name': 'SHA256SUMS'}]}
            def fetch(url, limit):
                return (hashlib.sha256(data).hexdigest() + '  ' + name + '\n').encode() if url.endswith('SHA256SUMS') else data
            with patch.object(opencode_install, 'latest', return_value=release), patch.object(opencode_install, 'target', return_value='darwin-arm64'), patch.object(opencode_install, 'fetch', side_effect=fetch), patch.object(opencode_install.subprocess, 'run') as run:
                run.return_value.returncode = 0
                run.return_value.stdout = 'opencode v2.4.2\n'
                path, tag = opencode_install.install(root / 'home', root / 'bin')
                self.assertEqual(tag, 'axurion-v2.4.2')
                self.assertEqual(path.read_bytes(), binary)
                path.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'alterado'): opencode_install.install(root / 'home', root / 'bin')

    def test_no_release_does_not_replace_existing(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(opencode_install, 'latest', side_effect=ValueError('nenhuma release')):
            path = Path(directory) / 'axurion-opencode'
            path.write_text('original')
            with self.assertRaises(ValueError): opencode_install.install(Path(directory), Path(directory))
            self.assertEqual(path.read_text(), 'original')
