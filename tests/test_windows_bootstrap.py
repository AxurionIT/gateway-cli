import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PWSH = shutil.which('powershell.exe') if os.name == 'nt' else shutil.which('pwsh')


@unittest.skipUnless(PWSH and os.name == 'nt', 'requires PowerShell on Windows')
class WindowsBootstrapTests(unittest.TestCase):
    def run_bootstrap(self, scenario):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'dist').mkdir()
            (root / 'dist' / 'gateway-cli.pyz').write_bytes(b'fixture')
            shutil.copy(ROOT / 'install.ps1', root / 'install.ps1')
            script = r'''
$script:installed = $false
function global:Get-Command {
    param($Name, $ErrorAction, $CommandType)
    if ($Name -in @('python', 'python.exe', 'py', 'py.exe')) {
        if ($script:installed) { return @{ Source = 'fake-python' } }
        return $null
    }
    if ($Name -in @('winget', 'winget.exe')) { return @{ Source = 'fake-winget' } }
    Microsoft.PowerShell.Core\Get-Command @PSBoundParameters
}
function global:Read-Host { param($Prompt) return 's' }
function global:fake-winget { $script:installed = $true; $global:LASTEXITCODE = 0; Write-Host 'WINGET-CALLED' }
function global:fake-python {
    $global:LASTEXITCODE = 0
    if ($args -contains 'venv') { Write-Host 'PYTHON-FOUND'; $global:LASTEXITCODE = 1 }
}
try {
    if ($env:SCENARIO -eq 'offline') { & "$env:FIXTURE\install.ps1" -Offline -NoSetup }
    else { & "$env:FIXTURE\install.ps1" -NoSetup }
} catch { Write-Host $_; exit 1 }
'''
            env = dict(os.environ, SCENARIO=scenario, FIXTURE=str(root))
            return subprocess.run([PWSH, '-NoProfile', '-NonInteractive', '-Command', script],
                                  env=env, text=True, capture_output=True)

    def test_installs_missing_python_with_consent(self):
        result = self.run_bootstrap('online')
        self.assertIn('WINGET-CALLED', result.stdout)
        self.assertIn('PYTHON-FOUND', result.stdout)

    def test_offline_never_invokes_winget(self):
        result = self.run_bootstrap('offline')
        self.assertNotIn('WINGET-CALLED', result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Python 3.11+', result.stdout)
