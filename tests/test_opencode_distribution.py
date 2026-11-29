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
    def test_discovery_preferred_and_fallback(self):
        adapter = HARNESSES['opencode']
        with patch('gateway_cli.harnesses.adapters.shutil.which', side_effect=lambda name: {'axurion-opencode': '/bin/axurion-opencode', 'opencode': '/bin/opencode'}.get(name)):
            self.assertEqual(adapter.detect(), '/bin/axurion-opencode')
        with patch('gateway_cli.harnesses.adapters.shutil.which', side_effect=lambda name: '/bin/opencode' if name == 'opencode' else None):
            self.assertEqual(adapter.detect(), '/bin/opencode')

    def test_both_launch_paths_preserve_gateway_environment(self):
        config = {'base_url': 'https://example.com/v1', 'model': 'astra-coding', 'effort': 'high', 'storage': 'env', 'default_harness': 'opencode'}
        with tempfile.TemporaryDirectory() as directory, patch.object(cli, 'config', return_value=config), patch.object(cli, 'get_key', return_value='test-key'), patch.object(cli, 'request', return_value=({'data': [{'id': 'astra-coding'}]}, 1)), patch.object(cli.updater, 'background'), patch.object(cli.HARNESSES['opencode'], 'detect', return_value='/bin/axurion-opencode'), patch.object(cli.HARNESSES['opencode'], 'configured', return_value=True), patch.object(cli.subprocess, 'call', return_value=0) as call:
            for args in ([], ['opencode']):
                self.assertEqual(cli.main(['--home', directory, *args]), 0)
                self.assertEqual(call.call_args.args[0][:2], ['/bin/axurion-opencode', '--standalone'])
                env = call.call_args.kwargs['env']
                self.assertEqual(env['AXURION_API_KEY'], 'test-key')
                self.assertEqual(env['OPENCODE_DISABLE_AUTOUPDATE'], '1')
                self.assertEqual(json.loads(env['OPENCODE_CONFIG_CONTENT'])['model'], 'axurion/astra-coding')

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
