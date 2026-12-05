#!/usr/bin/env python3
"""Start an isolated full stack, run pytest, and always remove owned resources."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import json
import importlib.util
import fcntl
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
                                   cwd=directory, text=True).strip()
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
        missing = [name for name in ['pytest', 'playwright', 'xdist', 'httpx', 'psycopg', 'uvicorn']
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


def cleanup_resources(processes, logs, container, artifacts, database_started):
    errors = []
    for process in reversed(processes):
        try:
            stop_process(process)
        except Exception as error:
            errors.append(f'Process {process.pid}: {error}')
    for log in logs:
        try:
            log.close()
        except OSError as error:
            errors.append(f'Log: {error}')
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


def wait_http(url, process, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError(f'Server exited before becoming ready: {url}')
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (OSError, TimeoutError):
            pass
        time.sleep(0.2)
    raise RuntimeError(f'Timed out waiting for {url}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['parallel', 'serial', 'individual'], default='parallel')
    parser.add_argument('--test', default='')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--skip-install', action='store_true')
    parser.add_argument('--artifacts-dir', type=Path, default=ROOT / 'artifacts')
    parser.add_argument('--ui-dir', type=Path, default=ROOT.parent / 'connection-e2e-angular')
    parser.add_argument('--api-dir', type=Path, default=ROOT.parent / 'connection-e2e-python')
    args = parser.parse_args()
    if args.mode == 'individual' and not args.test:
        parser.error('--mode individual requires --test tests/test_e2e.py::test_name')
    if args.test and not re.fullmatch(r'tests/[A-Za-z0-9_/-]+\.py::[A-Za-z0-9_]+', args.test):
        parser.error('--test must be a node ID under tests/')
    if args.workers < 1:
        parser.error('--workers must be positive')
    ui, api = args.ui_dir.resolve(), args.api_dir.resolve()
    try:
        with ExitStack() as locks:
            for directory in sorted({ROOT, ui}, key=str):
                locks.enter_context(workspace_lock(lock_path(directory)))
            preflight(ui, api, args.skip_install)
            return execute(args, ui, api)
    except (RuntimeError, OSError) as error:
        parser.error(str(error))


def execute(args, ui, api):
    artifacts = args.artifacts_dir.resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    for name in ['junit.xml', 'isolation.json', 'timings.json', 'versions.json',
                 'ui.log', 'api.log', 'postgres.log']:
        (artifacts / name).unlink(missing_ok=True)
    shutil.rmtree(artifacts / 'playwright', ignore_errors=True)
    start = time.perf_counter()
    timing = {'started_at': datetime.now(timezone.utc).isoformat(), 'mode': args.mode,
              'workers': args.workers if args.mode == 'parallel' else 1, 'stages': {}}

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

    processes, logs = [], []
    stop = threading.Event()
    database_started = False
    container = f'connection-e2e-{uuid4().hex[:12]}'
    image = json.loads((ROOT / 'runtime.json').read_text())['postgres_image']
    api_port, ui_port = free_port(), free_port()
    while ui_port == api_port:
        ui_port = free_port()
    env = os.environ.copy()
    env.update(API_URL=f'http://127.0.0.1:{api_port}', BASE_URL=f'http://127.0.0.1:{ui_port}')
    code = 1

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    def start_db():
        nonlocal database_started
        with stage('database_start'):
            subprocess.run(['docker', 'run', '--rm', '-d', '--name', container,
                            '-e', 'POSTGRES_USER=e2e', '-e', 'POSTGRES_PASSWORD=e2e',
                            '-e', 'POSTGRES_DB=connection_e2e', '-p', '127.0.0.1::5432', image], check=True)
            database_started = True
            mapping = subprocess.check_output(['docker', 'port', container, '5432/tcp'], text=True).strip()
            for _ in range(90):
                if stop.is_set():
                    raise RuntimeError('Database startup cancelled')
                ready = subprocess.run(['docker', 'exec', container, 'pg_isready', '-h', '127.0.0.1',
                                        '-U', 'e2e', '-d', 'connection_e2e'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        return process

    def run_command(command, directory):
        process = subprocess.Popen(command, cwd=directory, env=env, start_new_session=True)
        processes.append(process)
        result = process.wait()
        if result:
            raise subprocess.CalledProcessError(result, command)

    signal.signal(signal.SIGTERM, interrupt)
    try:
        if not args.skip_install:
            with stage('install'):
                run_command([sys.executable, str(ROOT / 'scripts/install.py'),
                             '--ui-dir', str(ui), '--api-dir', str(api)], ROOT)
        with ThreadPoolExecutor(max_workers=2) as executor:
            database = executor.submit(start_db)
            try:
                with stage('ui_build'):
                    run_command(['npm', 'run', 'build'], ui)
                # No development server/rebuild: use the production files built above.
                ui_process = spawn('ui', [sys.executable, str(ROOT / 'scripts/serve_ui.py'),
                                         '--directory', str(ui / 'dist/connection-e2e-angular/browser'),
                                         '--api-target', env['API_URL'], '--port', str(ui_port)], ui)
                env['DATABASE_URL'] = database.result()
                api_process = spawn('api', [sys.executable, '-m', 'uvicorn', 'app.main:app',
                                           '--host', '127.0.0.1', '--port', str(api_port)], api)
                with stage('server_ready'):
                    waiting = [executor.submit(wait_http, env['BASE_URL'], ui_process),
                               executor.submit(wait_http, env['API_URL'] + '/api/health', api_process)]
                    for ready in waiting:
                        ready.result()
            except BaseException:
                stop.set()
                raise
        versions = {}
        for name, directory in [('ui', ui), ('api', api), ('e2e', ROOT)]:
            versions[name] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=directory, text=True).strip()
        versions['postgres_image'] = image
        (artifacts / 'versions.json').write_text(json.dumps(versions, indent=2) + '\n')
        command = [sys.executable, '-m', 'pytest', '--base-url', env['BASE_URL'],
                   '--junitxml', str(artifacts / 'junit.xml'),
                   '--output', str(artifacts / 'playwright'), '--durations=10']
        if args.mode == 'parallel':
            command += ['-n', str(args.workers), '--dist', 'worksteal']
        if args.test:
            command.append(args.test)
        with stage('tests'):
            test_process = subprocess.Popen(command, cwd=ROOT, env=env, start_new_session=True)
            processes.append(test_process)
            code = test_process.wait()
        with stage('isolation'):
            import psycopg
            with psycopg.connect(env['DATABASE_URL']) as db:
                counts = {name: db.execute(f'SELECT count(*) FROM {name}').fetchone()[0]
                          for name in ['projects', 'tasks', 'comments']}
                version = db.execute('SHOW server_version').fetchone()[0]
            result = {f'remaining_{name}': count for name, count in counts.items()}
            result['postgres_version'] = version
            (artifacts / 'isolation.json').write_text(json.dumps(result, indent=2) + '\n')
            if any(counts.values()):
                raise RuntimeError('Test fixtures left data behind; see artifacts/isolation.json')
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
            errors = cleanup_resources(processes, logs, container, artifacts, database_started)
            if errors:
                timing['cleanup_errors'] = errors
                print('\n'.join(errors), file=sys.stderr)
                code = code or 1
        timing['total_seconds'] = round(time.perf_counter() - start, 3)
        timing['exit_code'] = code
        (artifacts / 'timings.json').write_text(json.dumps(timing, indent=2) + '\n')
        print(f"[e2e] total: {timing['total_seconds']:.3f}s (exit={code})", flush=True)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
