#!/usr/bin/env python3
"""Install Python/Chromium, npm dependencies, and the DB image concurrently."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ui-dir', type=Path, default=ROOT.parent / 'connection-e2e-angular')
    parser.add_argument('--api-dir', type=Path, default=ROOT.parent / 'connection-e2e-python')
    parser.add_argument('--with-deps', action='store_true')
    args = parser.parse_args()

    def python_and_browser():
        subprocess.run([sys.executable, '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.txt'),
                        '-r', str(args.api_dir / 'requirements.txt')], check=True)
        command = [sys.executable, '-m', 'playwright', 'install']
        if args.with_deps:
            command.append('--with-deps')
        subprocess.run([*command, 'chromium'], check=True)

    image = json.loads((ROOT / 'runtime.json').read_text())['postgres_image']
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [
            executor.submit(python_and_browser),
            executor.submit(subprocess.run, ['npm', 'ci', '--prefer-offline', '--no-audit', '--no-fund'],
                            cwd=args.ui_dir, check=True),
            executor.submit(subprocess.run, ['docker', 'pull', image], check=True),
        ]
        # Resolve every task, including on failure, before returning to caller cleanup.
        errors = []
        for future in futures:
            try:
                future.result()
            except Exception as error:
                errors.append(error)
        if errors:
            raise errors[0]


if __name__ == '__main__':
    main()
