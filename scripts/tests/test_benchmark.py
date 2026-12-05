"""A fast or successful-looking run must not pass with incomplete evidence."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parents[1]))
from benchmark import evidence, summarize


class EvidenceTests(unittest.TestCase):
    def make_evidence(self, path, tests=57):
        def write(name, value):
            (path / name).write_text(json.dumps(value))
        write('timings.json', {'exit_code': 0, 'workers': 4, 'mode': 'parallel',
                              'total_seconds': 2, 'stages': {'tests': 1}})
        write('isolation.json', {f'remaining_{table}': 0 for table in ['projects', 'tasks', 'comments']})
        write('versions.json', {'ui': 'a', 'api': 'b', 'e2e': 'c'})
        (path / 'junit.xml').write_text('<testsuites><testsuite time="1">' +
                                       '<testcase />' * tests + '</testsuite></testsuites>')

    def read(self, path):
        return evidence(path, 4, {'ui': 'a', 'api': 'b', 'e2e': 'c'}, 57, 0)

    def test_suite_can_grow_beyond_fifty(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.make_evidence(path)
            self.assertEqual(self.read(path)[-1], [])

    def test_missing_test_or_malformed_evidence_is_invalid(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.make_evidence(path, tests=56)
            self.assertIn('test counts differ', ';'.join(self.read(path)[-1]))
            (path / 'timings.json').write_text('{broken')
            (path / 'junit.xml').write_text('<broken')
            errors = ';'.join(self.read(path)[-1])
            self.assertIn('timings.json', errors)
            self.assertIn('junit.xml', errors)

    def test_missing_elapsed_time_cannot_be_a_fast_valid_run(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.make_evidence(path)
            (path / 'timings.json').write_text(json.dumps(
                {'exit_code': 0, 'workers': 4, 'mode': 'parallel', 'total_seconds': None}))
            self.assertIn('missing or invalid elapsed time', self.read(path)[-1])

    def test_invalid_fastest_sample_is_excluded_and_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            rows = [dict(valid=True, warmup=False, workers=4, pytest_seconds=5,
                         total_seconds=8, tests_stage_seconds=6),
                    dict(valid=False, warmup=False, workers=4, pytest_seconds=0,
                         total_seconds=0, tests_stage_seconds=None)]
            summarize(path, rows, [4], 2, 'failed')
            summary = json.loads((path / 'summary.json').read_text())
            self.assertEqual(summary['invalid_runs'], 1)
            self.assertEqual(summary['completed_measurements'], 1)
            self.assertEqual(summary['workers']['4']['total_seconds']['median'], 8)
