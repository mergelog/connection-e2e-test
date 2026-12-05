"""Operational regressions; no Docker, browser or application required."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parents[1]))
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


class CleanupTests(unittest.TestCase):
    def test_exited_leader_still_has_its_process_group_stopped(self):
        process = Mock(pid=123456)
        process.poll.return_value = 0
        with patch.object(runner.os, 'killpg') as kill:
            runner.stop_process(process)
        self.assertEqual([call.args[1] for call in kill.call_args_list],
                         [runner.signal.SIGTERM, runner.signal.SIGKILL])

    def test_log_timeout_does_not_prevent_container_removal(self):
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(runner.subprocess, 'run', side_effect=[
                 subprocess.TimeoutExpired('logs', 5), Mock(returncode=0)]) as run:
            errors = runner.cleanup_resources([], [], 'owned', Path(temp), True)
        self.assertEqual(len(errors), 1)
        self.assertEqual(run.call_args_list[-1].args[0], ['docker', 'rm', '-f', 'owned'])

    def test_one_bad_process_does_not_skip_remaining_cleanup(self):
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(runner, 'stop_process', side_effect=[OSError('gone'), None]) as stop, \
             patch.object(runner.subprocess, 'run', return_value=Mock(returncode=0)):
            errors = runner.cleanup_resources([Mock(pid=1), Mock(pid=2)], [], 'owned', Path(temp), True)
        self.assertEqual(stop.call_count, 2)
        self.assertEqual(len(errors), 1)


class WorkspaceLockTests(unittest.TestCase):
    def test_second_owner_fails_and_lock_is_reusable(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'run.lock'
            with runner.workspace_lock(path):
                with self.assertRaisesRegex(RuntimeError, 'separate worktree'):
                    with runner.workspace_lock(path):
                        self.fail('Concurrent run acquired the lock')
            with runner.workspace_lock(path):
                pass

    def test_error_releases_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'run.lock'
            with self.assertRaises(ValueError), runner.workspace_lock(path):
                raise ValueError('failure')
            with runner.workspace_lock(path):
                pass


class SelectionTests(unittest.TestCase):
    def test_conflicting_selection_is_rejected_before_startup(self):
        result = subprocess.run([sys.executable, str(Path(runner.__file__)), '--last-failed',
                                 '--test', 'tests/test_e2e.py::test_create_task'],
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn('cannot be combined', result.stderr)

    def test_selector_cannot_escape_test_directory(self):
        result = subprocess.run([sys.executable, str(Path(runner.__file__)),
                                 '--test', 'tests/../../outside.py::test_x'],
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn('node ID under tests', result.stderr)


class TimeoutTests(unittest.TestCase):
    def test_real_hung_process_is_bounded_and_reaped(self):
        process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                   start_new_session=True)
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                runner.wait_process(process, 0.05)
        finally:
            runner.stop_process(process)
        self.assertIsNotNone(process.returncode)

    def test_startup_failure_cancels_other_waits(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            runner.wait_process(Mock(), 60, stop)
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            runner.wait_http('http://127.0.0.1:1', Mock(), 60, stop)

    def test_non_finite_timeout_rejected_before_preparation(self):
        command = [sys.executable, str(Path(runner.__file__)), '--test-timeout', 'nan']
        result = subprocess.run(command, text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn('finite and positive', result.stderr)


if __name__ == '__main__':
    unittest.main()
