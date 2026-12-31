#!/usr/bin/env python3
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Summarize git diff size from the merge base for review planning.'
    )
    parser.add_argument('--repo', default='.', help='Repository path')
    parser.add_argument(
        '--base',
        default='HEAD~1',
        help='Base revision whose merge base with --head is used as the diff start',
    )
    parser.add_argument(
        '--head',
        default='HEAD',
        help='Head revision compared against the merge base with --base',
    )
    return parser.parse_args()


def is_shallow_repository(repo: Path) -> bool:
    result = subprocess.run(
        ['git', '-C', str(repo), 'rev-parse', '--is-shallow-repository'],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and result.stdout.strip() == 'true'


def main() -> int:
    args = parse_args()
    repo = Path(args.repo).resolve()
    revision_range = f'{args.base}...{args.head}'
    result = subprocess.run(
        ['git', '-C', str(repo), 'diff', '--numstat', revision_range],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.strip() or 'git diff failed'
        if 'no merge base' in message.lower() and is_shallow_repository(repo):
            message = (
                f'{message}\n'
                'Repository is shallow; fetch more history (e.g. git fetch --unshallow) '
                'if the revisions share a common ancestor.'
            )
        print(message)
        return result.returncode
    files = 0
    added = 0
    deleted = 0
    for line in result.stdout.splitlines():
        parts = line.split('	')
        if len(parts) != 3:
            continue
        a, d, _ = parts
        if a.isdigit():
            added += int(a)
        if d.isdigit():
            deleted += int(d)
        files += 1
    print(f'files={files}')
    print(f'added={added}')
    print(f'deleted={deleted}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
