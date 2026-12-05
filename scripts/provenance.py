"""Identify the actual worktree, including changes that a commit SHA misses."""
import hashlib
import os
from pathlib import Path
import subprocess


def git(directory, *args):
    return subprocess.check_output(['git', *args], cwd=directory, timeout=15)


def snapshot(directory):
    directory = Path(directory)
    status = git(directory, 'status', '--porcelain=v1', '--untracked-files=all').decode().strip()
    untracked = {}
    for raw in git(directory, 'ls-files', '--others', '--exclude-standard', '-z').split(b'\0'):
        if not raw:
            continue
        name = os.fsdecode(raw)
        path = directory / name
        digest = hashlib.sha256()
        if path.is_symlink():
            digest.update(os.fsencode(os.readlink(path)))
        else:
            with path.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
        untracked[name] = digest.hexdigest()
    return {'sha': git(directory, 'rev-parse', 'HEAD').decode().strip(),
            'dirty': bool(status), 'status': status,
            'tracked_diff_sha256': hashlib.sha256(git(directory, 'diff', '--binary', 'HEAD')).hexdigest(),
            'untracked_sha256': untracked}
