import hashlib
import os
import platform
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(os.name == 'nt', 'POSIX bootstrap')
class InstallerRuntimeTests(unittest.TestCase):
    def run_installer(self, corrupt=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dist = root / 'dist'
            dist.mkdir()
            installer = root / 'install.sh'
            installer.write_bytes((ROOT / installer.name).read_bytes())
            machine = 'arm64' if platform.machine() in ('aarch64', 'arm64') else 'x64'
            runtime = dist / f'axurion-runtime-{platform.system().lower()}-{machine}'
            runtime.write_text('#!/bin/sh\necho "RUN $*"\n')
            package = dist / 'gateway-cli.pyz'
            package.write_bytes(b'fixture')
            for file in (runtime, package):
                digest = hashlib.sha256(file.read_bytes()).hexdigest()
                file.with_name(file.name + '.sha256').write_text(digest + '  ' + file.name + '\n')
            if corrupt:
                runtime.write_bytes(b'bad')
            env = dict(os.environ, AXURION_HOME=str(root / 'home with spaces'), PYTHON='/missing')
            return subprocess.run(['bash', str(installer), '--offline', '--no-setup'],
                                  env=env, text=True, capture_output=True)

    def test_uses_private_runner(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('gateway-cli.pyz install --refresh-launcher --offline', result.stdout)

    def test_rejects_corrupt_binary(self):
        result = self.run_installer(True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('SHA-256', result.stderr)
        self.assertNotIn('RUN ', result.stdout)
