#!/usr/bin/env python3
"""Benchmark worker counts sequentially against the same isolated E2E stack."""
import argparse
import csv
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import platform
import shutil
import signal
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET

from provenance import snapshot


def capture(*command, cwd=None):
    return subprocess.check_output(command, cwd=cwd, text=True, timeout=60).strip()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def read_json(path):
    return json.loads(path.read_text()) if path.exists() else {}


def complete_case_report(report, expected):
    cases = report.get('cases')
    if (report.get('exit_code') != 0 or report.get('case_count') != expected
            or not isinstance(cases, list) or len(cases) != expected):
        return False
    ids = []
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get('nodeid'), str):
            return False
        ids.append(case['nodeid'])
        phases = case.get('phases')
        if not isinstance(phases, dict) or set(phases) != {'setup', 'call', 'teardown'}:
            return False
        for phase in phases.values():
            if not isinstance(phase, dict) or phase.get('outcome') != 'passed':
                return False
            seconds = phase.get('seconds')
            if type(seconds) not in [int, float] or not math.isfinite(seconds) or seconds < 0:
                return False
    return len(set(ids)) == expected


def summarize(output, rows, workers, planned, state):
    measured = [row for row in rows if row['valid'] and not row['warmup']]
    summary = {'state': state, 'completed_measurements': len(measured),
               'invalid_runs': sum(not row['valid'] for row in rows),
               'planned_measurements': planned, 'workers': {}}
    for count in workers:
        samples = [row for row in measured if row['workers'] == count]
        if not samples:
            continue
        entry = {'runs': len(samples)}
        for metric in ('pytest_seconds', 'total_seconds', 'tests_stage_seconds'):
            values = [row[metric] for row in samples]
            entry[metric] = {'median': round(statistics.median(values), 3),
                             'min': min(values), 'max': max(values)}
        summary['workers'][str(count)] = entry
    baseline = summary['workers'].get('1')
    if baseline:
        for entry in summary['workers'].values():
            for metric in ('pytest_seconds', 'total_seconds'):
                base, value = baseline[metric]['median'], entry[metric]['median']
                entry[metric]['speedup_vs_1'] = round(base / value, 3)
                entry[metric]['reduction_percent_vs_1'] = round((1-value/base)*100, 2)
    write_json(output / 'summary.json', summary)
    write_json(output / 'runs.json', rows)
    if rows:
        with (output / 'runs.csv').open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    lines = ['# E2E worker benchmark', '',
             f'State: {state}. Valid measured runs: {len(measured)}/{planned}.', '',
             'Warmup and installation excluded. Total includes runner preflight, build, startup and cleanup.',
             f"Invalid runs: {summary['invalid_runs']} (excluded from timing summaries).", '',
             '| Workers | Runs | pytest median s | Total median s | Total min–max s |',
             '| ---: | ---: | ---: | ---: | ---: |']
    for count, entry in summary['workers'].items():
        total = entry['total_seconds']
        lines.append(f"| {count} | {entry['runs']} | {entry['pytest_seconds']['median']:.3f} "
                     f"| {total['median']:.3f} | {total['min']:.3f}–{total['max']:.3f} |")
    (output / 'summary.md').write_text('\n'.join(lines) + '\n')


def evidence(artifacts, count, commits, expected_tests, code):
    errors = []
    def document(name):
        try:
            value = json.loads((artifacts / name).read_text())
            if not isinstance(value, dict):
                raise ValueError('expected an object')
            return value
        except (OSError, ValueError) as error:
            errors.append(f'{name}: {error}')
            return {}
    timing, isolation, versions = [document(name) for name in
                                    ['timings.json', 'isolation.json', 'versions.json']]
    counts = dict.fromkeys(['tests', 'failures', 'errors', 'skipped'], 0)
    pytest_seconds = None
    try:
        root = ET.parse(artifacts / 'junit.xml').getroot()
        cases = list(root.iter('testcase'))
        counts = {'tests': len(cases), **{key: sum(case.find(tag) is not None for case in cases)
                  for key, tag in [('failures', 'failure'), ('errors', 'error'), ('skipped', 'skipped')]}}
        suites = [suite for suite in root.iter('testsuite') if suite.find('testsuite') is None]
        pytest_seconds = round(sum(float(suite.attrib['time']) for suite in suites), 3)
        if not math.isfinite(pytest_seconds) or pytest_seconds <= 0:
            raise ValueError('invalid testsuite time')
    except (OSError, ValueError, KeyError, ET.ParseError) as error:
        errors.append(f'junit.xml: {error}')
    if code != 0 or timing.get('exit_code') != 0:
        errors.append('runner failed')
    if timing.get('workers') != count or timing.get('mode') != 'parallel':
        errors.append('execution settings differ')
    if counts != {'tests': expected_tests, 'failures': 0, 'errors': 0, 'skipped': 0}:
        errors.append(f'test counts differ from expected {expected_tests}: {counts}')
    tables = isolation.get('checked_tables', ['projects', 'tasks', 'comments'])
    if (not isinstance(tables, list) or not all(isinstance(table, str) for table in tables)
            or not {'projects', 'tasks', 'comments'}.issubset(tables)):
        tables = ['projects', 'tasks', 'comments']
        errors.append('invalid checked table inventory')
    remaining = {key: value for key, value in isolation.items() if key.startswith('remaining_')}
    if (any(type(isolation.get(f'remaining_{table}')) is not int or
            isolation.get(f'remaining_{table}') != 0 for table in tables)
            or any(type(value) is not int or value != 0 for value in remaining.values())):
        errors.append('isolation not proven')
    if timing.get('schema_version') == 2:
        if 'checked_tables' not in isolation:
            errors.append('checked table inventory missing')
        report = document('case-results.json')
        if not complete_case_report(report, expected_tests):
            errors.append('case phase evidence incomplete')
        if not (artifacts / 'pytest.log').is_file() or not (artifacts / 'case-events.jsonl').is_file():
            errors.append('test diagnostics missing')
    if any(versions.get(key) != value for key, value in commits.items()):
        errors.append('commit mismatch')
    if versions.get('worktrees_unchanged') is False:
        errors.append('sources changed during execution')
    stages = timing.get('stages', {})
    if not isinstance(stages, dict):
        stages = {}
    for value in [timing.get('total_seconds'), stages.get('tests')]:
        if type(value) not in [int, float] or not math.isfinite(value) or value <= 0:
            errors.append('missing or invalid elapsed time')
    return timing, isolation, counts, pytest_seconds, stages, errors


def run_case(e2e, output, count, repeat, warmup, commits, expected_tests,
             directories, worktrees, isolated_artifacts):
    label = f'warmup-w{count}' if warmup else f'w{count}-run{repeat}'
    destination = output / label
    destination.mkdir()
    command = [sys.executable, str(e2e / 'scripts/run.py'), '--skip-install',
               '--mode', 'parallel', '--workers', str(count)]
    if isolated_artifacts:
        command += ['--artifacts-dir', str(destination / 'artifacts')]
    if {key: snapshot(path) for key, path in directories.items()} != worktrees:
        raise RuntimeError('Sources changed before measurement; restart the benchmark')
    write_json(destination / 'command.json', command)
    started = datetime.now(timezone.utc).isoformat()
    load_start = os.getloadavg()[0]
    print(f'[benchmark] START {label}', flush=True)
    try:
        with (destination / 'run.log').open('w') as log:
            process = subprocess.Popen(command, cwd=e2e, text=True,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       bufsize=1)
            try:
                for line in process.stdout:
                    log.write(line)
                    log.flush()
                    if '[e2e]' in line or 'passed' in line or 'FAILED' in line or 'ERROR' in line:
                        print(f'[{label}] {line.rstrip()}', flush=True)
                code = process.wait()
            except BaseException:
                process.terminate()
                try:
                    process.wait(timeout=45)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise
    finally:
        artifacts = e2e / 'artifacts'
        if artifacts.exists() and not isolated_artifacts:
            shutil.copytree(artifacts, destination / 'artifacts')
    artifacts = destination / 'artifacts'
    timing, isolation, counts, pytest_seconds, stages, errors = evidence(
        artifacts, count, commits, expected_tests, code)
    if {key: snapshot(path) for key, path in directories.items()} != worktrees:
        errors.append('sources changed during measurement')
    valid = not errors
    row = {'label': label, 'workers': count, 'repeat': repeat, 'warmup': warmup,
           'valid': valid, 'started_at_utc': started, 'exit_code': code, **counts,
           'pytest_seconds': pytest_seconds,
           'total_seconds': timing.get('total_seconds'),
           **{f'{key}_seconds': stages.get(key) for key in
              ('ui_build', 'database_start', 'server_ready', 'isolation', 'cleanup')},
           **{f'remaining_{table}': isolation.get(f'remaining_{table}')
              for table in ('projects', 'tasks', 'comments')},
           'load_1m_start': round(load_start, 3),
           'load_1m_end': round(os.getloadavg()[0], 3),
           'tests_stage_seconds': stages.get('tests'), 'validation_errors': '; '.join(errors)}
    write_json(destination / 'result.json', row)
    print(f"[benchmark] END {label}: valid={valid} total={row['total_seconds']}s", flush=True)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, nargs='+', default=list(range(1, 10)))
    parser.add_argument('--repeats', type=int, default=3)
    args = parser.parse_args()
    workers = sorted(set(args.workers))
    if args.repeats < 1 or min(workers) < 1:
        parser.error('workers and repeats must be positive')
    workspace, output = args.workspace.resolve(), args.output.resolve()
    e2e = workspace / 'connection-e2e-test'
    directories = {'ui': workspace / 'connection-e2e-angular',
                   'api': workspace / 'connection-e2e-python', 'e2e': e2e}
    if any(output.is_relative_to(path) for path in directories.values()):
        parser.error('output must be outside all target repositories')
    worktrees = {key: snapshot(path) for key, path in directories.items()}
    commits = {key: tree['sha'] for key, tree in worktrees.items()}
    dirty = {key: tree['status'] for key, tree in worktrees.items()}
    if any(dirty.values()):
        parser.error(f'target repositories have uncommitted or untracked changes: {dirty}')
    collected = capture(sys.executable, '-m', 'pytest', '--collect-only', '-q', '--color=no',
                        '-o', 'addopts=', cwd=e2e)
    expected_tests = sum(line.startswith('tests/') and '::' in line for line in collected.splitlines())
    if not expected_tests:
        parser.error('no E2E tests collected')
    isolated_artifacts = '--artifacts-dir' in capture(sys.executable, str(e2e / 'scripts/run.py'), '--help')
    order = []
    for repeat in range(1, args.repeats+1):
        offset = ((repeat-1)//2 * (len(workers)//2)) % len(workers)
        sequence = workers[offset:] + workers[:offset]
        if repeat % 2 == 0:
            sequence.reverse()
        order.extend((count, repeat) for count in sequence)
    output.mkdir(parents=True, exist_ok=False)
    metadata = {
        'started_at_utc': datetime.now(timezone.utc).isoformat(),
        'python': sys.version, 'python_executable': sys.executable,
        'node': capture('node', '--version'), 'npm': capture('npm', '--version'),
        'platform': platform.platform(), 'cpu_affinity_count': len(os.sched_getaffinity(0)),
        'lscpu': json.loads(capture('lscpu', '--json')), 'memory': capture('free', '-b'),
        'commits': commits, 'worktrees': worktrees, 'dirty_tracked_files': dirty,
        'expected_tests': expected_tests, 'isolated_artifacts': isolated_artifacts,
        'docker': capture('docker', 'version'),
        'postgres_image': read_json(e2e / 'runtime.json')['postgres_image'],
        'postgres_digests': json.loads(capture('docker', 'image', 'inspect',
                          read_json(e2e / 'runtime.json')['postgres_image'],
                          '--format', '{{json .RepoDigests}}')),
        'packages': capture(sys.executable, '-m', 'pip', 'freeze').splitlines(),
        'environment': {key: os.environ.get(key) for key in
                        ('CI', 'NODE_OPTIONS', 'NG_BUILD_MAX_WORKERS', 'PYTEST_ADDOPTS',
                         'PYTEST_PLUGINS', 'GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT',
                         'GITHUB_SHA', 'RUNNER_OS', 'RUNNER_ARCH', 'ImageOS', 'ImageVersion')},
        'warmup': {'workers': max(workers), 'excluded_from_summary': True},
        'measurement_order': [{'workers': count, 'repeat': repeat} for count, repeat in order],
        'method': 'Sequential full-stack runs on one runner; installed dependencies; warm '
                  'Angular cache; fresh DB/API/UI per run; xdist worksteal including workers=1.'
    }
    write_json(output / 'environment.json', metadata)
    rows = []
    state = 'failed'
    def interrupt(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    try:
        for count, repeat, warmup in [(max(workers), 0, True),
                                       *((count, repeat, False) for count, repeat in order)]:
            row = run_case(e2e, output, count, repeat, warmup, commits, expected_tests,
                           directories, worktrees, isolated_artifacts)
            rows.append(row)
            summarize(output, rows, workers, len(order), 'running')
            if not row['valid']:
                raise RuntimeError(f"{row['label']} failed validation; see {output}")
        state = 'complete'
    except KeyboardInterrupt:
        state = 'interrupted'
        raise
    finally:
        summarize(output, rows, workers, len(order), state)
    print('[benchmark] COMPLETE', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
