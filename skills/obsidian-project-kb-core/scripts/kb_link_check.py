#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path, PurePosixPath

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import kb_common as common  # type: ignore

WIKILINK_RE = re.compile(r'\[\[([^\]]+)\]\]')
NOTE_SUFFIXES = ('.md', '.canvas')


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Check wikilinks inside the bound project KB.')
    parser.add_argument('--cwd', default='.')
    parser.add_argument('--project-id', default='')
    return parser.parse_args()


def normalize_target(target: str) -> tuple[str, bool]:
    target = target.replace(r'\|', '|').split('|', 1)[0].split('#', 1)[0].strip()
    for suffix in NOTE_SUFFIXES:
        if target.endswith(suffix):
            return target[:-len(suffix)], True
    return target, False


def build_targets(project_root: Path) -> tuple[set[str], dict[str, int], dict[str, set[str]]]:
    exact_notes: set[str] = set()
    note_counts: dict[str, int] = {}
    attachments: dict[str, set[str]] = {}
    for path in project_root.rglob('*'):
        if not path.suffix or not path.is_file():
            continue
        ref = str(path.relative_to(project_root)).replace(os.sep, '/')
        # Notes resolve without their extension; images, PDFs and other attachments need it.
        if path.suffix in NOTE_SUFFIXES:
            exact_notes.add(ref[:-len(path.suffix)])
            note_counts[path.stem] = note_counts.get(path.stem, 0) + 1
        else:
            attachments.setdefault(path.name, set()).add(ref)
    return exact_notes, note_counts, attachments


def main() -> None:
    args = parse_args()
    repo_root = common.find_repo_root(Path(args.cwd).expanduser().resolve())
    binding = common.resolve_binding(repo_root, args.project_id or None)
    exact_notes, note_counts, attachments = build_targets(binding.project_root)
    broken: list[dict[str, str]] = []

    for path in sorted(binding.project_root.rglob('*.md')):
        rel = str(path.relative_to(binding.project_root)).replace(os.sep, '/')
        if rel.startswith('_system/'):
            continue
        text = path.read_text(encoding='utf-8')
        for raw in WIKILINK_RE.findall(text):
            target, explicit_note = normalize_target(raw)
            if not target or target.startswith('#'):
                continue
            if target in exact_notes:
                continue
            basename = PurePosixPath(target).name
            # An explicit note like plot.png.md must not resolve to plot.png.
            files = None if explicit_note else attachments.get(basename)
            if files:
                if target in files or ('/' not in target and len(files) == 1):
                    continue
            elif note_counts.get(basename) == 1:
                continue
            broken.append({'file': rel, 'target': target})

    payload = {
        'project_id': binding.project_id,
        'project_root': str(binding.project_root),
        'broken_links': broken,
        'broken_count': len(broken),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
