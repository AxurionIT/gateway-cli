import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'nt', 'Windows bootstrap')
class WindowsBootstrapTests(unittest.TestCase):
    def test_missing_and_corrupt_offline_runner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dist = root / 'dist'
            dist.mkdir()
            script = root / 'install.ps1'
            shutil.copy(ROOT / script.name, script)
            runner = dist / 'axurion-runtime-windows-x64.exe'
            for error in ('Missing offline asset', 'SHA-256'):
                result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive',
                                         '-File', str(script), '-Offline', '-NoSetup'],
                                        env=dict(os.environ, AXURION_HOME=str(root / 'home')),
                                        capture_output=True, text=True, errors='replace')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertFalse((root / 'home').exists())
                runner.write_bytes(b'corrupt')
                runner.with_suffix('.exe.sha256').write_text('0' * 64)
