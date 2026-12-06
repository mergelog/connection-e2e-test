# シャーディングPoC終了に伴い、専用実装／検査をコメントアウトして無効化。
# 理由: 174件では準備・集約の追加コストに見合う安定した全体短縮を確認できなかった。
# 通常実行は1台・既定4 workers。測定結果と復帰範囲: docs/e2e-sharding.md
# 再評価時は共通workflow・起動workflow・runner・専用実装・検査を一式で戻す。
# 以下は参照用に保存した測定済みコード。
# """Shards must never turn missing, duplicated or failed work into a green suite."""
# import copy
# import importlib.util
# import json
# import os
# from pathlib import Path
# import subprocess
# import sys
# import tempfile
# import unittest
# from unittest.mock import patch
#
# sys.path.insert(0, str(Path(__file__).parents[1]))
# from sharding import aggregate, partition, positive_integer, prepare_plan
#
#
# class PartitionTests(unittest.TestCase):
#     def test_uneven_partition_is_complete_disjoint_and_independent_of_collection_order(self):
#         ids = [f'tests/test_demo.py::test_case[{i}]' for i in range(11)]
#         groups = [partition(ids, i, 4) for i in range(1, 5)]
#         actual = [n for group in groups for n in group['selected_nodeids']]
#         self.assertEqual(sorted(actual), sorted(ids))
#         self.assertEqual(len(actual), len(set(actual)))
#         self.assertEqual(groups[1], partition(list(reversed(ids)), 2, 4))
#
#     def test_invalid_numbers_duplicates_and_empty_shards_are_rejected(self):
#         for ids, index, total in [([], 1, 1), (['a', 'a'], 1, 1), (['a'], 2, 2),
#                                   (['a'], 0, 2), (['a'], 1, 0), (['a'], 1, 17)]:
#             with self.subTest(ids=ids, index=index, total=total), self.assertRaises(ValueError):
#                 partition(ids, index, total)
#         for value in ['0', '-1', '1.5', 'nan', 'inf', '17']:
#             with self.subTest(value=value), self.assertRaises(ValueError):
#                 positive_integer(value, 'shards', 16)
#
#     def test_invalid_input_fails_before_github_requests(self):
#         env = {'E2E_MODE': 'parallel', 'E2E_TEST': '', 'E2E_WORKERS': '4', 'E2E_SHARDS': '0'}
#         with patch.dict(os.environ, env), patch('sharding.urlopen') as request:
#             with self.assertRaises(ValueError):
#                 prepare_plan()
#             request.assert_not_called()
#
#
# class AcceptanceTests(unittest.TestCase):
#     def fixture(self, root):
#         ids = [f'tests/test_demo.py::test_case[{i}]' for i in range(5)]
#         plan = {'shards': 2, 'workers': 4, 'mode': 'parallel', 'workload': 'all',
#                 'case_timeout': 30, 'refs': {'ui': 'a' * 40, 'api': 'b' * 40, 'e2e': 'c' * 40}}
#         tables = ['comments', 'external_imports', 'project_notes', 'projects', 'tasks']
#         for index in [1, 2]:
#             directory = root / f'shard-{index}'
#             directory.mkdir()
#             manifest = partition(ids, index, 2)
#             def write(name, value):
#                 (directory / name).write_text(json.dumps(value))
#             write('shard-manifest.json', manifest)
#             write('case-results.json', {'exit_code': 0, 'case_count': len(manifest['selected_nodeids']),
#                                        'cases': [{'nodeid': n, 'phases': {
#                                            p: {'outcome': 'passed'} for p in ['setup', 'call', 'teardown']}}
#                                            for n in manifest['selected_nodeids']]})
#             write('timings.json', {'exit_code': 0, 'workers': 4, 'mode': 'parallel', 'workload': 'all',
#                                   'case_timeout': 30, 'shard_index': index, 'shard_total': 2,
#                                   'total_seconds': 5, 'stages': {'tests': 3, 'cleanup': .1}})
#             snapshots = {name: {'sha': sha, 'dirty': False} for name, sha in plan['refs'].items()}
#             write('versions.json', {**plan['refs'], 'worktrees': snapshots, 'worktrees_end': snapshots,
#                                     'worktrees_unchanged': True, 'postgres_image': 'postgres:fixed',
#                                     'postgres_image_id': 'sha256:image'})
#             write('isolation.json', {'checked_tables': tables,
#                                      **{'remaining_' + table: 0 for table in tables}})
#             xml = '<testsuites><testsuite>'
#             for nodeid in manifest['selected_nodeids']:
#                 xml += f'<testcase classname="tests.test_demo" name="{nodeid.split("::")[1]}" />'
#             (directory / 'junit.xml').write_text(xml + '</testsuite></testsuites>')
#         return plan
#
#     def mutate(self, root, filename, change):
#         path = root / 'shard-1' / filename
#         data = json.loads(path.read_text())
#         change(data)
#         path.write_text(json.dumps(data))
#
#     def test_complete_shards_are_accepted(self):
#         with tempfile.TemporaryDirectory() as temp:
#             root = Path(temp)
#             result = aggregate(root, self.fixture(root))
#             self.assertTrue(result['valid'])
#             self.assertEqual(result['case_count'], 5)
#             self.assertEqual([row['case_count'] for row in result['results']], [3, 2])
#
#     def test_corrupt_partial_and_failed_evidence_is_rejected(self):
#         mutations = [
#             ('shard-manifest.json', lambda d: d.update(index=2)),
#             ('shard-manifest.json', lambda d: d['selected_nodeids'].pop()),
#             ('shard-manifest.json', lambda d: d['all_nodeids'].append('tests/test_demo.py::extra')),
#             ('case-results.json', lambda d: d['cases'].pop()),
#             ('case-results.json', lambda d: d['cases'].append(copy.deepcopy(d['cases'][0]))),
#             ('case-results.json', lambda d: d['cases'][0]['phases'].pop('teardown')),
#             ('case-results.json', lambda d: d['cases'][0]['phases']['call'].update(outcome='skipped')),
#             ('timings.json', lambda d: d.update(exit_code=1)),
#             ('timings.json', lambda d: d.update(cleanup_errors=['container remains'])),
#             ('timings.json', lambda d: d.update(workers=8)),
#             ('timings.json', lambda d: d.update(total_seconds=float('nan'))),
#             ('versions.json', lambda d: d.update(ui='wrong-sha')),
#             ('versions.json', lambda d: d['worktrees']['ui'].update(dirty=True)),
#             ('versions.json', lambda d: d.update(worktrees_unchanged=False)),
#             ('isolation.json', lambda d: d.update(remaining_tasks=1)),
#             ('isolation.json', lambda d: d.pop('remaining_comments')),
#         ]
#         for filename, change in mutations:
#             with self.subTest(filename=filename, change=mutations.index((filename, change))), \
#                     tempfile.TemporaryDirectory() as temp:
#                 root = Path(temp)
#                 plan = self.fixture(root)
#                 self.mutate(root, filename, change)
#                 with self.assertRaises((ValueError, KeyError)):
#                     aggregate(root, plan)
#
#     def test_missing_shard_and_false_junit_are_rejected(self):
#         with tempfile.TemporaryDirectory() as temp:
#             root = Path(temp)
#             plan = self.fixture(root)
#             junit = root / 'shard-1/junit.xml'
#             junit.write_text(junit.read_text().replace('test_case[0]', 'test_other[0]'))
#             with self.assertRaisesRegex(ValueError, 'JUnit case IDs'):
#                 aggregate(root, plan)
#             (root / 'shard-2/shard-manifest.json').unlink()
#             with self.assertRaisesRegex(ValueError, 'missing or extra'):
#                 aggregate(root, plan)
#
#
# @unittest.skipUnless(importlib.util.find_spec('pytest') and importlib.util.find_spec('xdist'),
#                      'Run with installed E2E dependencies')
# class PluginTests(unittest.TestCase):
#     def test_real_pytest_workers_obey_partition_and_detect_collection_drift(self):
#         repo = Path(__file__).resolve().parents[2]
#         with tempfile.TemporaryDirectory() as temp:
#             root = Path(temp)
#             (root / 'pytest.ini').write_text('[pytest]\nmarkers =\n    slow: selected workload\n')
#             (root / 'test_demo.py').write_text(
#                 'import pytest\n@pytest.mark.slow\n@pytest.mark.parametrize("i", range(5))\n'
#                 'def test_case(i):\n    assert i >= 0\n\ndef test_other():\n    pass\n')
#             env = {**os.environ, 'PYTHONPATH': str(repo)}
#             manifest = root / 'manifest.json'
#             common = [sys.executable, '-m', 'pytest', '-q', '-p', 'scripts.shard_plugin',
#                       '--shard-total', '2', '--shard-index', '1', '--shard-manifest', str(manifest),
#                       '-m', 'slow']
#             def run(options):
#                 return subprocess.run(common + options, cwd=root, env=env, capture_output=True,
#                                       text=True, timeout=30)
#             collection = run(['--collect-only', '-n', '0'])
#             self.assertEqual(collection.returncode, 0, collection.stdout + collection.stderr)
#             data = json.loads(manifest.read_text())
#             self.assertEqual(len(data['all_nodeids']), 5)
#             self.assertEqual(len(data['selected_nodeids']), 3)
#             execution = run(['-n', '2', '--junitxml', str(root / 'junit.xml')])
#             self.assertEqual(execution.returncode, 0, execution.stdout + execution.stderr)
#             self.assertIn('3 passed', execution.stdout)
#             (root / 'test_demo.py').write_text((root / 'test_demo.py').read_text().replace('range(5)', 'range(7)'))
#             changed = run(['-n', '0'])
#             self.assertNotEqual(changed.returncode, 0)
#             self.assertIn('collection changed', changed.stdout + changed.stderr)
#
#
# if __name__ == '__main__':
#     unittest.main()
