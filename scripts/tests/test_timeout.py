"""A hard case deadline must stop the process and preserve partial diagnostics."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


@unittest.skipUnless(importlib.util.find_spec('pytest_timeout'), 'Run with installed E2E dependencies')
class CaseTimeoutTests(unittest.TestCase):
    def test_hung_case_is_bounded_and_partial_events_survive(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / 'test_hang.py').write_text(
                'import time, pytest\nfrom pathlib import Path\n'
                '@pytest.fixture\ndef owned():\n    Path(__file__).with_name("owned").touch()\n    yield\n    Path(__file__).with_name("cleaned").touch()\n'
                'def test_hang(owned):\n    time.sleep(20)\n')
            script_path = str(Path(__file__).resolve().parents[1])
            (path / 'conftest.py').write_text(
                f'import sys\nsys.path.insert(0, {script_path!r})\nfrom case_report import CaseReport\n'
                f'def pytest_configure(config):\n    config.pluginmanager.register(CaseReport({str(path / "cases.json")!r}))\n')
            started = time.monotonic()
            result = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-o', 'addopts=',
                                     '--timeout=.2', '--timeout-method=thread', '--junitxml', str(path / 'junit.xml'),
                                     str(path / 'test_hang.py')], cwd=path, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertLess(time.monotonic() - started, 4)
            self.assertTrue((path / 'owned').exists())
            self.assertFalse((path / 'cleaned').exists())
            self.assertFalse((path / 'junit.xml').exists())
            self.assertIn('Timeout', result.stdout + result.stderr)
            self.assertIn('test_hang', (path / 'case-events.jsonl').read_text())
