"""Release build. The runner includes dependencies, the updatable CLI stays in the pyz."""
import hashlib
import platform
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
system = platform.system().lower()
cpu = {"aarch64":"arm64", "arm64":"arm64", "x86_64":"x64", "amd64":"x64"}[platform.machine().lower()]
name = f"axurion-runtime-{system}-{cpu}"
subprocess.run([sys.executable, "scripts/build.py"], cwd=root, check=True)
subprocess.run([
    sys.executable, "-m", "PyInstaller", "--onefile", "--noconfirm", "--log-level", "WARN",
    "--name", name, "--specpath", "build", "--paths", str(root),
    "--hidden-import", "gateway_cli.cli", "--collect-all", "keyring", "scripts/runtime.py",
], cwd=root, check=True)
runtime = root / "dist" / (name + (".exe" if system == "windows" else ""))
package = root / "dist/gateway-cli.pyz"
subprocess.run([runtime, package, "--version"], check=True)
for file in (runtime, package):
    file.with_name(file.name + ".sha256").write_text(
        hashlib.sha256(file.read_bytes()).hexdigest() + "  " + file.name + "\n", encoding="ascii"
    )
