#!/usr/bin/env python3
"""Benchmark worker counts sequentially against the same isolated E2E stack."""
import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET


def capture(*command, cwd=None):
    return subprocess.check_output(command, cwd=cwd, text=True).strip()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def read_json(path):
    return json.loads(path.read_text()) if path.exists() else {}


def summarize(output, rows, workers, planned, state):
    measured = [row for row in rows if row['valid'] and not row['warmup']]
    summary = {'state': state, 'completed_measurements': len(measured),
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
             'Warmup and installation excluded. Total includes build, startup and cleanup.', '',
             '| Workers | Runs | pytest median s | Total median s | Total min–max s |',
             '| ---: | ---: | ---: | ---: | ---: |']
    for count, entry in summary['workers'].items():
        total = entry['total_seconds']
        lines.append(f"| {count} | {entry['runs']} | {entry['pytest_seconds']['median']:.3f} "
                     f"| {total['median']:.3f} | {total['min']:.3f}–{total['max']:.3f} |")
    (output / 'summary.md').write_text('\n'.join(lines) + '\n')


def run_case(e2e, output, count, repeat, warmup, commits):
    label = f'warmup-w{count}' if warmup else f'w{count}-run{repeat}'
    destination = output / label
    destination.mkdir()
    command = [sys.executable, str(e2e / 'scripts/run.py'), '--skip-install',
               '--mode', 'parallel', '--workers', str(count)]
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
        if artifacts.exists():
            shutil.copytree(artifacts, destination / 'artifacts')
    artifacts = destination / 'artifacts'
    timing = read_json(artifacts / 'timings.json')
    isolation = read_json(artifacts / 'isolation.json')
    versions = read_json(artifacts / 'versions.json')
    junit = artifacts / 'junit.xml'
    suites = ET.parse(junit).getroot().findall('.//testsuite') if junit.exists() else []
    counts = {key: sum(int(suite.get(key, 0)) for suite in suites)
              for key in ('tests', 'failures', 'errors', 'skipped')}
    valid = (code == 0 and timing.get('exit_code') == 0
             and timing.get('workers') == count and timing.get('mode') == 'parallel'
             and counts == {'tests': 50, 'failures': 0, 'errors': 0, 'skipped': 0}
             and all(isolation.get(f'remaining_{table}') == 0
                     for table in ('projects', 'tasks', 'comments'))
             and all(versions.get(key) == value for key, value in commits.items()))
    stages = timing.get('stages', {})
    row = {'label': label, 'workers': count, 'repeat': repeat, 'warmup': warmup,
           'valid': valid, 'started_at_utc': started, 'exit_code': code, **counts,
           'pytest_seconds': round(sum(float(s.get('time', 0)) for s in suites), 3),
           'total_seconds': timing.get('total_seconds'),
           **{f'{key}_seconds': stages.get(key) for key in
              ('ui_build', 'database_start', 'server_ready', 'isolation', 'cleanup')},
           **{f'remaining_{table}': isolation.get(f'remaining_{table}')
              for table in ('projects', 'tasks', 'comments')},
           'load_1m_start': round(load_start, 3),
           'load_1m_end': round(os.getloadavg()[0], 3),
           'tests_stage_seconds': stages.get('tests')}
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
    if output.is_relative_to(e2e / 'artifacts'):
        parser.error('output must be outside connection-e2e-test/artifacts')
    directories = {'ui': workspace / 'connection-e2e-angular',
                   'api': workspace / 'connection-e2e-python', 'e2e': e2e}
    commits = {key: capture('git', 'rev-parse', 'HEAD', cwd=path)
               for key, path in directories.items()}
    dirty = {key: capture('git', 'status', '--porcelain', '--untracked-files=no', cwd=path)
             for key, path in directories.items()}
    if any(dirty.values()):
        parser.error(f'target repositories have tracked changes: {dirty}')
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
        'commits': commits, 'dirty_tracked_files': dirty, 'docker': capture('docker', 'version'),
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
    try:
        for count, repeat, warmup in [(max(workers), 0, True),
                                       *((count, repeat, False) for count, repeat in order)]:
            row = run_case(e2e, output, count, repeat, warmup, commits)
            rows.append(row)
            summarize(output, rows, workers, len(order), 'running')
            if not row['valid']:
                raise RuntimeError(f"{row['label']} failed validation; see {output}")
        state = 'complete'
    finally:
        summarize(output, rows, workers, len(order), state)
    print('[benchmark] COMPLETE', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
