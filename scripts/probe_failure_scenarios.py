#!/usr/bin/env python3
"""Check E2E detection with deliberate UI mutations in an owned temporary worktree.

Build, setup and timeout failures never count as detecting the intended defect.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
VIEW, ROUTES = 'src/app/workbench.ts', 'src/app/app.routes.ts'


def probe_specs():
    return [
        ('stale-search', VIEW, 'if (generation !== this.searchGeneration) return;',
         '// MUTATION: accept stale responses',
         'test_search_reversed_responses[chromium-old-success]', '検索完了：「B API」 1件'),
        ('lost-trailing-edit', VIEW, 'if (this.note() !== body) this.saveNote();',
         "if (this.note() !== body) { clearTimeout(this.noteTimer); this.note.set(body); this.saveState.set('保存済み'); }",
         'test_autosave_edits_during_inflight_save[chromium]', '保存中'),
        ('wrong-task-id', VIEW, '.saveTask(this.id, { ...task, title: this.draftTitle.trim() }, task.id)',
         '.saveTask(this.id, { ...task, title: this.draftTitle.trim() }, this.tasks()[0].id)',
         'test_duplicate_titles_and_save_buttons_are_scoped[chromium]', 'このIDだけ変更'),
        ('missing-storage-sync', VIEW, "this.showDescription.set(event.newValue !== 'false');", 'return;',
         'test_storage_reload_and_same_context_tab_sync[chromium]', 'not to be checked'),
        ('missing-navigation-guard', ROUTES,
         "!view.hasUnsavedNote() || window.confirm('未保存のメモがあります。移動しますか？')", 'true',
         'test_unsaved_navigation_and_timer_cleanup[chromium-stay]', '未保存のメモがあります。移動しますか？'),
    ]


def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    ui_sha = subprocess.check_output(['git', '-C', str(args.ui_dir), 'rev-parse', 'HEAD'], text=True).strip()
    results = {'ui_sha': ui_sha, 'probes': []}
    with tempfile.TemporaryDirectory(prefix='e2e-failure-probes-') as temp:
        checkout = Path(temp) / 'ui'
        subprocess.run(['git', '-C', str(args.ui_dir), 'worktree', 'add', '--detach', str(checkout), ui_sha], check=True)
        try:
            (checkout / 'node_modules').symlink_to(args.ui_dir / 'node_modules', target_is_directory=True)
            originals = {name: (checkout / name).read_text() for name in [VIEW, ROUTES]}
            for name, filename, before, after, test, expected in probe_specs():
                for original_name, content in originals.items():
                    (checkout / original_name).write_text(content)
                original = originals[filename]
                if before not in original:
                    raise RuntimeError(f'Mutation anchor missing: {name}')
                changed = original.replace(before, after)
                (checkout / filename).write_text(changed)
                artifacts = args.output / name
                command = [sys.executable, str(ROOT / 'scripts/run.py'), '--skip-install',
                           '--mode', 'individual', '--test', f'tests/test_workbench.py::{test}',
                           '--ui-dir', str(checkout), '--artifacts-dir', str(artifacts)]
                env = os.environ.copy()
                env.pop('PYTEST_ADDOPTS', None)
                result = subprocess.run(command, cwd=ROOT, env=env, timeout=120)
                timing = json.loads((artifacts / 'timings.json').read_text())
                cases = json.loads((artifacts / 'case-results.json').read_text())['cases']
                xml = ET.parse(artifacts / 'junit.xml')
                failures = xml.findall('.//failure')
                isolation = json.loads((artifacts / 'isolation.json').read_text())
                counts = [v for k, v in isolation.items() if k.startswith('remaining_')]
                detected = (result.returncode == 1 and timing['exit_code'] == 1
                            and not timing.get('error') and not timing.get('cleanup_errors')
                            and len(cases) == 1 and len(failures) == 1
                            and cases[0]['phases']['setup']['outcome'] == 'passed'
                            and cases[0]['phases']['call']['outcome'] == 'failed'
                            and cases[0]['phases']['teardown']['outcome'] == 'passed'
                            and expected in failures[0].text and 'Timeout >' not in failures[0].text
                            and not xml.findall('.//error') and not xml.findall('.//skipped')
                            and bool(counts) and not any(counts))
                results['probes'].append({'name': name, 'test': test, 'file': filename,
                                         'before': before, 'after': after,
                                         'mutated_sha256': hashlib.sha256(changed.encode()).hexdigest(),
                                         'detected': detected, 'exit_code': result.returncode,
                                         'expected_failure_marker': expected, 'artifacts': str(artifacts)})
                (args.output / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n')
                print(f'[probe] {name}: detected={detected}', flush=True)
                if not detected:
                    raise RuntimeError(f'Expected assertion did not detect mutation: {name}')
        finally:
            subprocess.run(['git', '-C', str(args.ui_dir), 'worktree', 'remove', '--force', str(checkout)], check=True)
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ui-dir', type=Path, default=ROOT.parent / 'connection-e2e-angular')
    parser.add_argument('--output', type=Path, required=True, help='New artifact directory, never overwritten')
    args = parser.parse_args()
    args.ui_dir, args.output = args.ui_dir.resolve(), args.output.resolve()
    raise SystemExit(run(args))
