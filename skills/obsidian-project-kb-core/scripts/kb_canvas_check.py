#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import posixpath
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import kb_common as common  # type: ignore


def _validate_file_ref(vault_root: Path, file_ref: str) -> str | None:
    if (
        Path(file_ref).is_absolute()
        or PurePosixPath(file_ref).is_absolute()
        or PureWindowsPath(file_ref).is_absolute()
    ):
        return f'absolute-path: {file_ref}'
    if PureWindowsPath(file_ref).drive:
        return f'outside-vault: {file_ref}'
    normalized_ref = posixpath.normpath(file_ref.replace('\\', '/'))
    if normalized_ref == '..' or normalized_ref.startswith('../') or normalized_ref.startswith('/'):
        return f'outside-vault: {file_ref}'
    target = Path(os.path.normpath(vault_root.joinpath(*normalized_ref.split('/'))))
    if not target.is_relative_to(vault_root):
        return f'outside-vault: {file_ref}'
    if not target.exists():
        return f'missing-target: {file_ref}'
    if target.is_dir():
        return f'not-a-file: {file_ref}'
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Validate project canvas files.')
    parser.add_argument('--cwd', default='.')
    parser.add_argument('--project-id', default='')
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    repo_root = common.find_repo_root(Path(args.cwd).expanduser().resolve())
    binding = common.resolve_binding(repo_root, args.project_id or None)
    issues: list[dict[str, str]] = []
    for canvas_path in sorted((binding.project_root / 'Maps').rglob('*.canvas')):
        if not canvas_path.is_file():
            continue
        rel = str(canvas_path.relative_to(binding.project_root)).replace(os.sep, '/')
        try:
            data = json.loads(canvas_path.read_text(encoding='utf-8'))
        except Exception as exc:
            issues.append({'file': rel, 'issue': f'invalid-json: {exc}'})
            continue
        nodes = data.get('nodes', []) if isinstance(data, dict) else None
        if not isinstance(nodes, list):
            issues.append({'file': rel, 'issue': 'invalid-canvas-structure'})
            continue
        for node in nodes:
            if not isinstance(node, dict):
                issues.append({'file': rel, 'issue': 'invalid-node'})
                continue
            if node.get('type') != 'file':
                continue
            file_ref = str(node.get('file', '')).strip()
            if not file_ref:
                issues.append({'file': rel, 'issue': 'file-node-missing-path'})
                continue
            issue = _validate_file_ref(binding.vault_path, file_ref)
            if issue is not None:
                issues.append({'file': rel, 'issue': issue})

    payload = {
        'project_id': binding.project_id,
        'project_root': str(binding.project_root),
        'canvas_issues': issues,
        'issue_count': len(issues),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
