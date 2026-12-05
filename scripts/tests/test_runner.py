"""Operational regressions; no Docker, browser or application required."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('runner', Path(__file__).parents[1] / 'run.py')
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class PreflightTests(unittest.TestCase):
    def workspace(self, root):
        ui, api = root / 'ui', root / 'api'
        for directory, name in [(ui, 'package.json'), (ui, 'package-lock.json'),
                                (api, 'requirements.txt'), (api, 'app/main.py')]:
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        return ui, api

    def test_missing_workspace_does_not_start_docker(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(runner.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'Missing'):
                runner.preflight(Path(temp), Path(temp), False)
            run.assert_not_called()

    def test_unavailable_docker_has_actionable_error(self):
        with tempfile.TemporaryDirectory() as temp:
            ui, api = self.workspace(Path(temp))
            with patch.object(runner.shutil, 'which', return_value='/bin/tool'), \
                 patch.object(runner.subprocess, 'run', side_effect=subprocess.TimeoutExpired('docker', 15)):
                with self.assertRaisesRegex(RuntimeError, 'start Docker'):
                    runner.preflight(ui, api, False)


if __name__ == '__main__':
    unittest.main()
