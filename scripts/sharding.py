# シャーディングPoC終了に伴い、専用実装／検査をコメントアウトして無効化。
# 理由: 174件では準備・集約の追加コストに見合う安定した全体短縮を確認できなかった。
# 通常実行は1台・既定4 workers。測定結果と復帰範囲: docs/e2e-sharding.md
# 再評価時は共通workflow・起動workflow・runner・専用実装・検査を一式で戻す。
# 以下は参照用に保存した測定済みコード。
# """Deterministic shard assignment and fail-closed acceptance of all shard evidence."""
# import argparse
# from concurrent.futures import ThreadPoolExecutor
# import json
# import math
# import os
# from pathlib import Path
# import re
# from urllib.parse import quote
# from urllib.request import Request, urlopen
# import xml.etree.ElementTree as ET
#
#
# def require(condition, message):
#     if not condition:
#         raise ValueError(message)
#
#
# def partition(nodeids, index, total):
#     require(type(total) is int and 1 <= total <= 16, 'shard total must be between 1 and 16')
#     require(type(index) is int and 1 <= index <= total, 'shard index is out of range')
#     require(bool(nodeids) and all(isinstance(n, str) and n for n in nodeids), 'empty or invalid collection')
#     require(len(nodeids) == len(set(nodeids)), 'duplicate collected case IDs')
#     ordered = sorted(nodeids)
#     selected = ordered[index - 1::total]
#     require(bool(selected), 'empty shard; reduce shard count')
#     return {'schema_version': 1, 'policy': 'sorted-round-robin-v1', 'index': index,
#             'total': total, 'all_nodeids': ordered, 'selected_nodeids': selected}
#
#
# def validate_cases(directory, manifest):
#     directory = Path(directory)
#     require(manifest == partition(manifest['all_nodeids'], manifest['index'], manifest['total']),
#             'shard manifest differs from deterministic assignment')
#     expected = manifest['selected_nodeids']
#     report = json.loads((directory / 'case-results.json').read_text())
#     cases = report['cases']
#     actual = [case['nodeid'] for case in cases]
#     require(report['exit_code'] == 0 and report['case_count'] == len(expected), 'incomplete case report')
#     require(len(actual) == len(set(actual)) and sorted(actual) == expected, 'executed case IDs differ')
#     for case in cases:
#         require(set(case['phases']) == {'setup', 'call', 'teardown'} and
#                 all(phase['outcome'] == 'passed' for phase in case['phases'].values()),
#                 f"unsuccessful or missing phase: {case['nodeid']}")
#     xml = ET.parse(directory / 'junit.xml').getroot()
#     junit = list(xml.iter('testcase'))
#     def junit_id(nodeid):
#         parts = nodeid.split('::')
#         return ('.'.join([parts[0][:-3].replace('/', '.'), *parts[1:-1]]), parts[-1])
#     require(sorted((case.get('classname'), case.get('name')) for case in junit) ==
#             sorted(junit_id(nodeid) for nodeid in expected), 'JUnit case IDs differ')
#     require(not any(list(case) and any(child.tag in {'failure', 'error', 'skipped'} for child in case)
#                     for case in junit), 'JUnit contains failure, error or skip')
#     for suite in xml.iter('testsuite'):
#         require(all(int(suite.get(key, '0')) == 0 for key in ['failures', 'errors', 'skipped']),
#                 'JUnit suite is unsuccessful')
#     return actual
#
#
# def aggregate(root, plan):
#     manifests = sorted(Path(root).rglob('shard-manifest.json'))
#     require(len(manifests) == plan['shards'], 'missing or extra shard artifacts')
#     seen, all_ids, rows, baseline, tables = set(), None, [], None, None
#     for path in manifests:
#         directory = path.parent
#         manifest = json.loads(path.read_text())
#         index = manifest['index']
#         require(manifest['total'] == plan['shards'] and index not in seen, 'duplicate or wrong shard')
#         seen.add(index)
#         if all_ids is None:
#             all_ids = manifest['all_nodeids']
#         require(manifest['all_nodeids'] == all_ids, 'full collection differs between shards')
#         ids = validate_cases(directory, manifest)
#         timing = json.loads((directory / 'timings.json').read_text())
#         require(timing['exit_code'] == 0 and not timing.get('error') and not timing.get('cleanup_errors')
#                 and not timing.get('provenance_error') and 'cleanup' in timing['stages'],
#                 'runner or cleanup unsuccessful')
#         require(timing['workers'] == plan['workers'] and timing['mode'] == plan['mode'] and
#                 timing['workload'] == plan['workload'] and timing['case_timeout'] == plan['case_timeout']
#                 and timing['shard_index'] == index and timing['shard_total'] == plan['shards'],
#                 'runner options differ from plan')
#         for elapsed in [timing['total_seconds'], timing['stages']['tests']]:
#             require(isinstance(elapsed, (int, float)) and math.isfinite(elapsed) and elapsed > 0,
#                     'invalid elapsed time')
#         versions = json.loads((directory / 'versions.json').read_text())
#         require(versions['worktrees_unchanged'] is True and
#                 versions['worktrees'] == versions['worktrees_end'], 'sources changed')
#         for name, sha in plan['refs'].items():
#             require(versions[name] == sha and versions['worktrees'][name]['sha'] == sha and
#                     not versions['worktrees'][name]['dirty'], f'{name} source differs or is dirty')
#         image = (versions['postgres_image'], versions['postgres_image_id'])
#         if baseline is None:
#             baseline = image
#         require(image == baseline, 'database images differ between shards')
#         isolation = json.loads((directory / 'isolation.json').read_text())
#         checked = isolation['checked_tables']
#         require(bool(checked) and len(checked) == len(set(checked)) and
#                 {'projects', 'tasks', 'comments', 'project_notes', 'external_imports'} <= set(checked),
#                 'missing database tables')
#         require({key for key in isolation if key.startswith('remaining_')} ==
#                 {'remaining_' + name for name in checked} and
#                 all(isolation['remaining_' + name] == 0 for name in checked), 'database residue')
#         if tables is None:
#             tables = sorted(checked)
#         require(sorted(checked) == tables, 'database tables differ between shards')
#         rows.append({'index': index, 'case_count': len(ids), 'case_ids': sorted(ids),
#                      'total_seconds': timing['total_seconds'], 'tests_seconds': timing['stages']['tests'],
#                      'stages': timing['stages'], 'cleanup_success': True, 'database_empty': True})
#     require(seen == set(range(1, plan['shards'] + 1)), 'missing shard index')
#     executed = [nodeid for row in rows for nodeid in row['case_ids']]
#     require(len(executed) == len(set(executed)) and sorted(executed) == all_ids,
#             'shards have duplicate or missing case IDs')
#     return {'schema_version': 1, 'valid': True, 'refs': plan['refs'], 'shards': plan['shards'],
#             'workers_per_shard': plan['workers'], 'case_count': len(all_ids), 'case_ids': all_ids,
#             'failures': 0, 'errors': 0, 'skipped': 0, 'all_phases_passed': True,
#             'sources_clean_and_unchanged': True, 'database_empty': True, 'cleanup_success': True,
#             'max_runner_seconds': max(row['total_seconds'] for row in rows),
#             'sum_runner_seconds': round(sum(row['total_seconds'] for row in rows), 3),
#             'max_tests_seconds': max(row['tests_seconds'] for row in rows),
#             'results': sorted(rows, key=lambda row: row['index'])}
#
#
# def positive_integer(value, label, maximum=None):
#     number = float(value)
#     require(math.isfinite(number) and number.is_integer() and number >= 1 and
#             (maximum is None or number <= maximum), f'invalid {label}')
#     return int(number)
#
#
# def prepare_plan():
#     mode, test = os.environ['E2E_MODE'], os.environ['E2E_TEST']
#     workers = positive_integer(os.environ['E2E_WORKERS'], 'workers')
#     requested = positive_integer(os.environ['E2E_SHARDS'], 'shards', 16)
#     timeout = float(os.environ['E2E_CASE_TIMEOUT'])
#     require(math.isfinite(timeout) and timeout > 0, 'invalid case timeout')
#     require(mode in ['parallel', 'serial', 'individual'], 'invalid mode')
#     require(mode != 'individual' or bool(test), 'individual mode requires a test')
#     require(not test or re.fullmatch(r'tests/[A-Za-z0-9_/-]+\.py::[A-Za-z0-9_]+(?:\[[^\]\r\n]+\])?', test),
#             'test must be a node ID under tests/')
#     workload = os.environ['E2E_WORKLOAD']
#     require(workload in ['all', 'slow', 'instant'], 'invalid workload')
#     def resolve(name):
#         repo = {'ui': 'connection-e2e-angular', 'api': 'connection-e2e-python',
#                 'e2e': 'connection-e2e-test'}[name]
#         ref = quote(os.environ[f'E2E_{name.upper()}_REF'], safe='')
#         request = Request(f'https://api.github.com/repos/mergelog/{repo}/commits/{ref}',
#                           headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'],
#                                    'Accept': 'application/vnd.github+json'})
#         with urlopen(request, timeout=30) as response:
#             sha = json.load(response)['sha']
#         require(bool(re.fullmatch('[a-f0-9]{40}', sha)), 'invalid resolved SHA')
#         return name, sha
#     with ThreadPoolExecutor(max_workers=3) as pool:
#         refs = dict(pool.map(resolve, ['ui', 'api', 'e2e']))
#     shards = requested if mode == 'parallel' and not test else 1
#     plan = {'schema_version': 1, 'refs': refs, 'shards': shards, 'requested_shards': requested,
#             'workers': workers if mode == 'parallel' else 1, 'mode': mode,
#             'workload': workload, 'case_timeout': timeout}
#     Path('shard-plan.json').write_text(json.dumps(plan, indent=2) + '\n')
#     with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
#         for key, value in {**refs, 'shards': shards, 'workers': plan['workers'],
#                            'matrix': json.dumps(list(range(1, shards + 1)))}.items():
#             output.write(f'{key}={value}\n')
#     print(json.dumps(plan, indent=2))
#
#
# def main():
#     parser = argparse.ArgumentParser(description=__doc__)
#     sub = parser.add_subparsers(dest='command', required=True)
#     sub.add_parser('plan')
#     verify = sub.add_parser('aggregate')
#     verify.add_argument('--root', type=Path, required=True)
#     verify.add_argument('--plan', type=Path, required=True)
#     verify.add_argument('--output', type=Path, required=True)
#     args = parser.parse_args()
#     if args.command == 'plan':
#         prepare_plan()
#         return
#     try:
#         result = aggregate(args.root, json.loads(args.plan.read_text()))
#     except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as error:
#         result = {'schema_version': 1, 'valid': False, 'error': str(error)}
#     args.output.parent.mkdir(parents=True, exist_ok=True)
#     args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
#     print(json.dumps({key: value for key, value in result.items() if key not in ['results', 'case_ids']},
#                      ensure_ascii=False, indent=2))
#     if not result['valid']:
#         raise SystemExit(1)
#
#
# if __name__ == '__main__':
#     main()
