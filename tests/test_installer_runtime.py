import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(os.name == 'nt', 'POSIX bootstrap test')
class InstallerRuntimeTests(unittest.TestCase):
    def test_offline_reuses_existing_runtime_without_installing_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            distribution = root / 'distribution'
            (distribution / 'dist').mkdir(parents=True)
            (distribution / 'dist' / 'gateway-cli.pyz').write_bytes(b'fixture')
            (distribution / 'install.sh').write_bytes((ROOT / 'install.sh').read_bytes())
            log = root / 'calls'
            system = root / 'python'
            runtime = root / 'data' / 'axurion-cli' / 'venv' / 'bin' / 'python'
            runtime.parent.mkdir(parents=True)
            for executable, name in ((system, 'system'), (runtime, 'runtime')):
                executable.write_text(f'#!/bin/sh\nprintf "%s\\n" "{name} $*" >> "$CALL_LOG"\n')
                executable.chmod(0o755)
            env = dict(os.environ, PYTHON=str(system), XDG_DATA_HOME=str(root / 'data'), CALL_LOG=str(log))
            subprocess.run(['bash', str(distribution / 'install.sh'), '--offline', '--no-setup'], env=env, check=True)
            calls = log.read_text().splitlines()
            self.assertTrue(any(line.startswith('runtime ') and line.endswith(' install --refresh-launcher --offline') for line in calls), calls)
            self.assertFalse(any('-m pip' in line or '-m venv' in line for line in calls), calls)

    def test_offline_rejects_incompatible_existing_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            distribution = root / 'distribution'
            (distribution / 'dist').mkdir(parents=True)
            (distribution / 'dist' / 'gateway-cli.pyz').write_bytes(b'fixture')
            (distribution / 'install.sh').write_bytes((ROOT / 'install.sh').read_bytes())
            log = root / 'calls'
            python = root / 'python'
            python.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALL_LOG"\n')
            python.chmod(0o755)
            runtime = root / 'data' / 'axurion-cli' / 'venv' / 'bin' / 'python'
            runtime.parent.mkdir(parents=True)
            runtime.write_text('#!/bin/sh\nexit 1\n')
            runtime.chmod(0o755)
            env = dict(os.environ, PYTHON=str(python), XDG_DATA_HOME=str(root / 'data'), CALL_LOG=str(log))
            subprocess.run(['bash', str(distribution / 'install.sh'), '--offline', '--no-setup'], env=env, check=True)
            calls = log.read_text().splitlines()
            self.assertTrue(any(line.endswith(' install --refresh-launcher --offline') for line in calls), calls)
            self.assertFalse(any('-m pip' in line or '-m venv' in line for line in calls), calls)

    def test_offline_without_runtime_uses_selected_python(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            distribution = root / 'distribution'
            (distribution / 'dist').mkdir(parents=True)
            (distribution / 'dist' / 'gateway-cli.pyz').write_bytes(b'fixture')
            (distribution / 'install.sh').write_bytes((ROOT / 'install.sh').read_bytes())
            log = root / 'calls'
            python = root / 'python'
            python.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALL_LOG"\n')
            python.chmod(0o755)
            env = dict(os.environ, PYTHON=str(python), XDG_DATA_HOME=str(root / 'data'), CALL_LOG=str(log))
            subprocess.run(['bash', str(distribution / 'install.sh'), '--offline', '--no-setup'], env=env, check=True)
            calls = log.read_text().splitlines()
            self.assertTrue(any(line.endswith(' install --refresh-launcher --offline') for line in calls), calls)
            self.assertFalse(any('-m pip' in line or '-m venv' in line for line in calls), calls)
