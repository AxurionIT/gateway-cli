import re
import tomllib
import unittest
from pathlib import Path

from gateway_cli import __version__


class VersionMetadataTests(unittest.TestCase):
    def test_project_version_matches_runtime(self):
        pyproject = Path(__file__).resolve().parents[1] / 'pyproject.toml'
        with pyproject.open('rb') as file:
            metadata_version = tomllib.load(file)['project']['version']

        # Runtime releases use X.Y.Z or X.Y.Z-beta.N; metadata uses PEP 440.
        runtime = re.fullmatch(r'(\d+\.\d+\.\d+)(?:-beta\.(0|[1-9]\d*))?', __version__)
        self.assertIsNotNone(runtime, f'Unsupported runtime version: {__version__!r}')
        expected = runtime.group(1) + (f'b{runtime.group(2)}' if runtime.group(2) is not None else '')
        self.assertEqual(metadata_version, expected)
