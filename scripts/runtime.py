"""Private interpreter for the versioned Gateway CLI zipapp."""
import runpy
import sys
from pathlib import Path

if len(sys.argv) < 2 or Path(sys.argv[1]).name != "gateway-cli.pyz":
    sys.exit("Use axurion.")
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
