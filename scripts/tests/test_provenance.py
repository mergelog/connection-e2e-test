from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parents[1]))
from provenance import snapshot


class ProvenanceTests(unittest.TestCase):
    def test_sha_alone_does_not_hide_tracked_or_untracked_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                subprocess.run(['git', *args], cwd=root, check=True, capture_output=True)
            git('init', '-q')
            (root / 'source').write_text('original')
            (root / '.gitignore').write_text('artifacts/\n')
            git('add', '.')
            git('-c', 'user.name=Regression', '-c', 'user.email=test@example.invalid',
                'commit', '-qm', 'initial')
            clean = snapshot(root)
            (root / 'artifacts').mkdir()
            (root / 'artifacts/run.log').write_text('ignored')
            self.assertEqual(snapshot(root), clean)
            (root / 'source').write_text('changed')
            tracked = snapshot(root)
            self.assertTrue(tracked['dirty'])
            self.assertEqual(tracked['sha'], clean['sha'])
            self.assertNotEqual(tracked['tracked_diff_sha256'], clean['tracked_diff_sha256'])
            (root / 'new-source').write_text('version one')
            first = snapshot(root)
            (root / 'new-source').write_text('version two')
            second = snapshot(root)
            self.assertEqual(first['status'], second['status'])
            self.assertNotEqual(first['untracked_sha256'], second['untracked_sha256'])
