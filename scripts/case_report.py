"""Controller-side phase telemetry; append events survive suite interruption."""
from datetime import datetime, timezone
import json
from pathlib import Path
import statistics
import time


class CaseReport:
    def __init__(self, path):
        self.path = Path(path)
        self.events = self.path.with_name('case-events.jsonl')
        self.cases = {}

    def event(self, value):
        with self.events.open('a') as stream:
            stream.write(json.dumps(value, ensure_ascii=False) + '\n')

    def pytest_runtest_logstart(self, nodeid, location):
        self.event({'event': 'start', 'nodeid': nodeid, 'time': time.time()})

    def pytest_runtest_logreport(self, report):
        case = self.cases.setdefault(report.nodeid, {'nodeid': report.nodeid, 'phases': {},
                                                     'worker': getattr(report, 'worker_id', 'main'),
                                                     'workload': 'standard'})
        case['workload'] = getattr(report, 'e2e_workload', case['workload'])
        phase = {'seconds': round(report.duration, 6), 'outcome': report.outcome}
        case['phases'][report.when] = phase
        self.event({'event': 'report', 'nodeid': report.nodeid, 'phase': report.when,
                    'worker': case['worker'], 'workload': case['workload'], **phase})

    def pytest_sessionfinish(self, session, exitstatus):
        cases = list(self.cases.values())
        for case in cases:
            case['total_seconds'] = round(sum(p['seconds'] for p in case['phases'].values()), 6)
        groups = {}
        for name in ['standard', 'slow', 'instant']:
            selected = [case for case in cases if case['workload'] == name]
            calls = [case['phases']['call']['seconds'] for case in selected if 'call' in case['phases']]
            if selected:
                groups[name] = {'count': len(selected), 'call_seconds': {
                    'min': min(calls) if calls else None, 'max': max(calls) if calls else None,
                    'median': statistics.median(calls) if calls else None},
                    'phase_seconds_sum': {phase: round(sum(c['phases'].get(phase, {}).get('seconds', 0)
                                                          for c in selected), 6)
                                          for phase in ['setup', 'call', 'teardown']}}
        value = {'schema_version': 1, 'finished_at': datetime.now(timezone.utc).isoformat(),
                 'exit_code': int(exitstatus), 'case_count': len(cases), 'workloads': groups, 'cases': cases}
        self.path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
