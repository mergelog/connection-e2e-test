#!/usr/bin/env python3
"""Start an isolated full stack, run pytest, and always remove owned resources."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import json
import importlib.util
import fcntl
import math
import os
from pathlib import Path
import re
import signal
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
from urllib.request import urlopen
from uuid import uuid4

from provenance import snapshot
# シャーディングPoC終了。追加コストに見合う全体短縮を確認できず無効化。
# 通常実行に分割・収集・集約の追加処理を入れない。
# 復帰範囲と測定結果は docs/e2e-sharding.md を参照。
# from sharding import validate_cases

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def workspace_lock(path):
    """Protect shared builds, pytest cache and artifacts without queuing silently."""
    with path.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(f'Another E2E run owns {path}; use a separate worktree') from error
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def lock_path(directory):
    path = subprocess.check_output(['git', 'rev-parse', '--git-path', 'e2e-run.lock'],
                                   cwd=directory, text=True, timeout=15).strip()
    return directory / path


def preflight(ui, api, skip_install):
    """Reject unusable workspaces before installation, builds or DB creation."""
    for directory, filename in [(ui, 'package.json'), (ui, 'package-lock.json'),
                                (api, 'requirements.txt'), (api, 'app/main.py')]:
        if not (directory / filename).is_file():
            raise RuntimeError(f'Missing {directory / filename}; check --ui-dir / --api-dir')
    for command in ['git', 'npm', 'docker']:
        if not shutil.which(command):
            raise RuntimeError(f'Required command not found: {command}')
    try:
        subprocess.run(['docker', 'info'], check=True, timeout=15,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise RuntimeError('Docker is unavailable; start Docker before running E2E') from error
    if skip_install:
        missing = [name for name in ['pytest', 'playwright', 'xdist', 'pytest_timeout', 'httpx', 'psycopg', 'uvicorn']
                   if importlib.util.find_spec(name) is None]
        if missing:
            raise RuntimeError(f'Missing Python packages: {missing}; run without --skip-install')
        if not (ui / 'node_modules/.bin/ng').exists():
            raise RuntimeError('Angular dependencies missing; run without --skip-install')
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                raise RuntimeError('Chromium missing; run without --skip-install')


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def stop_process(process, timeout=5):
    """Stop the owned process group, including children of an exited leader."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        pass
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=timeout)


def cleanup_resources(processes, logs, container, artifacts, database_started, remove_database=True,
                      output_threads=()):
    errors = []
    for process in reversed(processes):
        try:
            stop_process(process)
        except Exception as error:
            errors.append(f'Process {process.pid}: {error}')
    for thread in output_threads:
        thread.join(timeout=5)
        if thread.is_alive():
            errors.append('Test output reader did not stop')
    for log in logs:
        try:
            log.close()
        except OSError as error:
            errors.append(f'Log: {error}')
    if not remove_database:
        return errors
    # Try removal even if docker run was interrupted before returning its ID.
    try:
        with (artifacts / 'postgres.log').open('w') as log:
            subprocess.run(['docker', 'logs', container], stdout=log,
                           stderr=subprocess.STDOUT, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as error:
        if database_started:
            errors.append(f'Database logs: {error}')
    try:
        result = subprocess.run(['docker', 'rm', '-f', container], timeout=10,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if database_started and result.returncode:
            errors.append(f'Could not remove owned container: {container}')
    except (OSError, subprocess.TimeoutExpired) as error:
        errors.append(f'Database cleanup: {error}')
    return errors


def wait_process(process, timeout, stop=None):
    end = time.monotonic() + timeout
    while True:
        if stop is not None and stop.is_set():
            raise RuntimeError('Command cancelled after another startup task failed')
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)
        try:
            return process.wait(timeout=min(0.2, remaining))
        except subprocess.TimeoutExpired:
            pass


def wait_http(url, process, timeout=60, stop=None):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if stop is not None and stop.is_set():
            raise RuntimeError(f'Server startup cancelled: {url}')
        if process.poll() is not None:
            raise RuntimeError(f'Server exited before becoming ready: {url}')
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (OSError, TimeoutError):
            pass
        if stop is not None:
            stop.wait(0.2)
        else:
            time.sleep(0.2)
    raise RuntimeError(f'Timed out waiting for {url}')


def selection_args(args):
    result = []
    if args.test:
        result += [args.test]
    elif args.last_failed:
        result += ['--last-failed', '--last-failed-no-failures', 'none']
    if args.workload != 'all':
        result += ['-m', args.workload]
    return result


def relay_output(process, log):
    """Persist pytest output while keeping normal terminal/CI progress."""
    try:
        for line in process.stdout:
            log.write(line)
            log.flush()
            print(line, end='', flush=True)
    finally:
        process.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['parallel', 'serial', 'individual'], default='parallel')
    parser.add_argument('--test', default='')
    parser.add_argument('--last-failed', action='store_true',
                        help='Rerun cached failures; fail before starting the stack if none exist')
    parser.add_argument('--fail-fast', action='store_true', help='Stop scheduling after the first failure')
    parser.add_argument('--workers', type=int, default=4)
    # parser.add_argument('--shard-index', type=int, default=1)
    # parser.add_argument('--shard-total', type=int, default=1,
    #                     help='Number of CI shards; local execution defaults to the full suite')
    parser.add_argument('--workload', choices=['all', 'slow', 'instant'], default='all',
                        help='Select a workload; all remains the full acceptance suite')
    parser.add_argument('--case-timeout', type=float, default=30,
                        help='Hard deadline per case including fixtures; runner reclaims resources')
    parser.add_argument('--skip-install', action='store_true')
    parser.add_argument('--artifacts-dir', type=Path, default=ROOT / 'artifacts')
    parser.add_argument('--command-timeout', type=float, default=600,
                        help='Maximum seconds for installation or UI build')
    parser.add_argument('--test-timeout', type=float, default=300)
    parser.add_argument('--startup-timeout', type=float, default=60)
    parser.add_argument('--ui-dir', type=Path, default=ROOT.parent / 'connection-e2e-angular')
    parser.add_argument('--api-dir', type=Path, default=ROOT.parent / 'connection-e2e-python')
    args = parser.parse_args()
    if args.mode == 'individual' and not args.test:
        parser.error('--mode individual requires --test tests/test_e2e.py::test_name')
    if args.test and not re.fullmatch(r'tests/[A-Za-z0-9_/-]+\.py::[A-Za-z0-9_]+(?:\[[^\]\r\n]+\])?', args.test):
        parser.error('--test must be a node ID under tests/')
    if args.test and args.last_failed:
        parser.error('--test and --last-failed cannot be combined')
    if args.workers < 1:
        parser.error('--workers must be positive')
    # if not 1 <= args.shard_index <= args.shard_total <= 16:
    #     parser.error('require 1 <= shard-index <= shard-total <= 16')
    # if args.shard_total > 1 and (args.mode != 'parallel' or args.test or args.last_failed):
    #     parser.error('multiple shards require parallel full/workload selection')
    if any(not math.isfinite(value) or value <= 0 for value in
           [args.command_timeout, args.test_timeout, args.startup_timeout, args.case_timeout]):
        parser.error('timeouts must be finite and positive')
    ui, api = args.ui_dir.resolve(), args.api_dir.resolve()
    start = time.perf_counter()
    try:
        preflight(ui, api, args.skip_install)
        preflight_seconds = round(time.perf_counter() - start, 3)
        with ExitStack() as locks:
            for directory in sorted({ROOT, ui}, key=str):
                locks.enter_context(workspace_lock(lock_path(directory)))
            return execute(args, ui, api, start, preflight_seconds)
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        parser.error(str(error))


def execute(args, ui, api, start, preflight_seconds):
    artifacts = args.artifacts_dir.resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    for name in ['junit.xml', 'isolation.json', 'timings.json', 'versions.json',
                 'ui.log', 'api.log', 'external.log', 'postgres.log', 'install.log', 'ui_build.log',
                 'collection.log', 'pytest.log', 'case-results.json', 'case-events.jsonl']:
        (artifacts / name).unlink(missing_ok=True)
    shutil.rmtree(artifacts / 'playwright', ignore_errors=True)
    timing = {'schema_version': 2, 'started_at': datetime.now(timezone.utc).isoformat(), 'mode': args.mode,
              'workers': args.workers if args.mode == 'parallel' else 1,
              'selection': selection_args(args), 'fail_fast': args.fail_fast,
              'workload': args.workload, 'case_timeout': args.case_timeout,
              # 'shard_index': args.shard_index, 'shard_total': args.shard_total,
              'stages': {'preflight': preflight_seconds}}

    @contextmanager
    def stage(name):
        begin = time.perf_counter()
        print(f'[e2e] {name}: start', flush=True)
        try:
            yield
        finally:
            elapsed = round(time.perf_counter() - begin, 3)
            timing['stages'][name] = elapsed
            print(f'[e2e] {name}: {elapsed:.3f}s', flush=True)

    processes, logs, output_threads = [], [], []
    stop = threading.Event()
    database_started = False
    database_attempted = False
    container = f'connection-e2e-{uuid4().hex[:12]}'
    image = json.loads((ROOT / 'runtime.json').read_text())['postgres_image']
    api_port, ui_port = free_port(), free_port()
    while ui_port == api_port:
        ui_port = free_port()
    external_port = free_port()
    while external_port in [api_port, ui_port]:
        external_port = free_port()
    env = os.environ.copy()
    env.update(API_URL=f'http://127.0.0.1:{api_port}', BASE_URL=f'http://127.0.0.1:{ui_port}')
    env['EXTERNAL_API_URL'] = f'http://127.0.0.1:{external_port}'
    env['E2E_CASE_REPORT'] = str(artifacts / 'case-results.json')
    timing['resources'] = {'postgres_container': container, 'api_url': env['API_URL'],
                           'ui_url': env['BASE_URL'], 'external_url': env['EXTERNAL_API_URL']}
    code = 1
    directories = {'ui': ui, 'api': api, 'e2e': ROOT}
    versions = {}

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    def start_db():
        nonlocal database_started, database_attempted
        with stage('database_start'):
            database_attempted = True
            subprocess.run(['docker', 'run', '--rm', '-d', '--name', container,
                            '-e', 'POSTGRES_USER=e2e', '-e', 'POSTGRES_PASSWORD=e2e',
                            '-e', 'POSTGRES_DB=connection_e2e', '-p', '127.0.0.1::5432', image],
                           check=True, timeout=args.command_timeout)
            database_started = True
            mapping = subprocess.check_output(['docker', 'port', container, '5432/tcp'],
                                              text=True, timeout=5).strip()
            deadline = time.monotonic() + args.startup_timeout
            while time.monotonic() < deadline:
                if stop.is_set():
                    raise RuntimeError('Database startup cancelled')
                ready = subprocess.run(['docker', 'exec', container, 'pg_isready', '-h', '127.0.0.1',
                                        '-U', 'e2e', '-d', 'connection_e2e'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                if ready.returncode == 0:
                    return f"postgresql://e2e:e2e@127.0.0.1:{mapping.rsplit(':', 1)[1]}/connection_e2e"
                stop.wait(0.2)
            raise RuntimeError('PostgreSQL did not become ready')

    def spawn(name, command, directory):
        log = (artifacts / f'{name}.log').open('w')
        logs.append(log)
        process = subprocess.Popen(command, cwd=directory, env=env, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        processes.append(process)
        timing['resources'].setdefault('processes', {})[name] = process.pid
        return process

    def run_command(command, directory, name):
        log_path = artifacts / f'{name}.log'
        with log_path.open('w') as log:
            process = subprocess.Popen(command, cwd=directory, env=env, start_new_session=True,
                                       stdout=log, stderr=subprocess.STDOUT)
            processes.append(process)
            result = wait_process(process, args.command_timeout, stop)
        if result:
            print(log_path.read_text(errors='replace')[-8000:], file=sys.stderr)
            raise subprocess.CalledProcessError(result, command)

    def build_ui():
        with stage('ui_build'):
            run_command(['npm', 'run', 'build'], ui, 'ui_build')

    signal.signal(signal.SIGTERM, interrupt)
    try:
        with stage('provenance'):
            worktrees = {name: snapshot(directory) for name, directory in directories.items()}
            versions = {name: tree['sha'] for name, tree in worktrees.items()}
            versions.update(postgres_image=image, worktrees=worktrees, command=sys.argv)
            (artifacts / 'versions.json').write_text(json.dumps(versions, indent=2) + '\n')
        if not args.skip_install:
            with stage('install'):
                run_command([sys.executable, str(ROOT / 'scripts/install.py'),
                             '--ui-dir', str(ui), '--api-dir', str(api)], ROOT, 'install')
    #     shard_options = ['-p', 'scripts.shard_plugin', '--shard-index', str(args.shard_index),
    #                      '--shard-total', str(args.shard_total), '--shard-manifest',
    #                      str(artifacts / 'shard-manifest.json')]
    #     with stage('collection'):
    #         run_command([sys.executable, '-m', 'pytest', '--collect-only', '-q', '-n', '0',
    #                      *shard_options, *selection_args(args)], ROOT, 'collection')
        if args.test or args.last_failed or args.workload != 'all':
            with stage('collection'):
                run_command([sys.executable, '-m', 'pytest', '--collect-only', '-q',
                             *selection_args(args)], ROOT, 'collection')
        with ThreadPoolExecutor(max_workers=2) as executor:
            database = executor.submit(start_db)
            try:
                building = executor.submit(build_ui)
                for prepared in as_completed([database, building]):
                    prepared.result()
                # No development server/rebuild: use the production files built above.
                ui_process = spawn('ui', [sys.executable, str(ROOT / 'scripts/serve_ui.py'),
                                         '--directory', str(ui / 'dist/connection-e2e-angular/browser'),
                                         '--api-target', env['API_URL'], '--port', str(ui_port)], ui)
                env['DATABASE_URL'] = database.result()
                external_process = spawn('external', [sys.executable, str(ROOT / 'scripts/mock_external.py'),
                                                     '--port', str(external_port)], ROOT)
                api_process = spawn('api', [sys.executable, '-m', 'uvicorn', 'app.main:app',
                                           '--host', '127.0.0.1', '--port', str(api_port)], api)
                with stage('server_ready'):
                    waiting = [executor.submit(wait_http, url, process, args.startup_timeout, stop)
                               for url, process in [(env['BASE_URL'], ui_process),
                                                    (env['API_URL'] + '/api/health', api_process),
                                                    (env['EXTERNAL_API_URL'] + '/health', external_process)]]
                    for ready in as_completed(waiting):
                        ready.result()
            except BaseException:
                stop.set()
                raise
        versions['postgres_image_id'] = subprocess.check_output(
            ['docker', 'inspect', container, '--format', '{{.Image}}'], text=True, timeout=5).strip()
        versions['postgres_digests'] = json.loads(subprocess.check_output(
            ['docker', 'image', 'inspect', versions['postgres_image_id'],
             '--format', '{{json .RepoDigests}}'], text=True, timeout=5))
        (artifacts / 'versions.json').write_text(json.dumps(versions, indent=2) + '\n')
        command = [sys.executable, '-m', 'pytest', '--base-url', env['BASE_URL'],
                   '--junitxml', str(artifacts / 'junit.xml'),
                   '--output', str(artifacts / 'playwright'), '--durations=10',
                   '--timeout', str(args.case_timeout), '--timeout-method=thread']
        if args.mode == 'parallel':
            command += ['-n', str(args.workers), '--dist', 'worksteal']
        else:
            command += ['-n', '0']
    #     command += [*shard_options, *selection_args(args)]
        command += selection_args(args)
        if args.fail_fast:
            command.append('--maxfail=1')
        with stage('tests'):
            log = (artifacts / 'pytest.log').open('w')
            logs.append(log)
            test_process = subprocess.Popen(command, cwd=ROOT, env=env, start_new_session=True,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, errors='replace', bufsize=1)
            processes.append(test_process)
            reader = threading.Thread(target=relay_output, args=(test_process, log), daemon=True)
            output_threads.append(reader)
            reader.start()
            code = wait_process(test_process, args.test_timeout)
    #     if code == 0:
    #         with stage('shard_validation'):
    #             validate_cases(artifacts, json.loads((artifacts / 'shard-manifest.json').read_text()))
        with stage('isolation'):
            import psycopg
            from psycopg import sql
            with psycopg.connect(env['DATABASE_URL'], connect_timeout=5,
                                 options='-c statement_timeout=5000') as db:
                tables = [row[0] for row in db.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")]
                counts = {name: db.execute(sql.SQL('SELECT count(*) FROM {}').format(
                    sql.Identifier('public', name))).fetchone()[0] for name in tables}
                version = db.execute('SHOW server_version').fetchone()[0]
            result = {f'remaining_{name}': count for name, count in counts.items()}
            result['checked_tables'] = tables
            result['postgres_version'] = version
            (artifacts / 'isolation.json').write_text(json.dumps(result, indent=2) + '\n')
            if any(counts.values()):
                raise RuntimeError(f'Test fixtures left data behind; see {artifacts / "isolation.json"}')
    except Exception as exc:
        traceback.print_exc()
        timing['error'] = f'{type(exc).__name__}: {exc}'
        code = 1
    except KeyboardInterrupt:
        code = 130
    finally:
        stop.set()
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        with stage('cleanup'):
            errors = cleanup_resources(processes, logs, container, artifacts, database_started,
                                       remove_database=database_attempted, output_threads=output_threads)
            if errors:
                timing['cleanup_errors'] = errors
                print('\n'.join(errors), file=sys.stderr)
                code = code or 1
        if versions:
            try:
                versions['worktrees_end'] = {name: snapshot(directory)
                                            for name, directory in directories.items()}
                versions['worktrees_unchanged'] = versions['worktrees'] == versions['worktrees_end']
                if not versions['worktrees_unchanged']:
                    timing['error'] = 'Worktree changed during execution; rerun against stable sources'
                    code = code or 1
                (artifacts / 'versions.json').write_text(json.dumps(versions, indent=2) + '\n')
            except Exception as error:
                timing['provenance_error'] = str(error)
                code = code or 1
        timing['total_seconds'] = round(time.perf_counter() - start, 3)
        timing['exit_code'] = code
        (artifacts / 'timings.json').write_text(json.dumps(timing, indent=2) + '\n')
        print(f"[e2e] total: {timing['total_seconds']:.3f}s (exit={code})", flush=True)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
