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
# A fence can start on the same line as a list marker or inside a quote.
OPENING_FENCE_RE = re.compile(r'^((?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*)(`{3,}|~{3,})(.*)$')
NOTE_SUFFIXES = ('.md', '.canvas')


def _is_closing_fence(line: str, fence_char: str, fence_len: int) -> bool:
    rest = line.lstrip(' \t>').rstrip(' \t')
    return len(rest) >= fence_len and set(rest) == {fence_char}


def _find_closing_backticks(line: str, start: int, tick_len: int) -> int:
    pos = start
    end = len(line)
    while pos < end:
        if line[pos] == '`':
            run_end = pos
            while run_end < end and line[run_end] == '`':
                run_end += 1
            if run_end - pos == tick_len:
                return run_end
            pos = run_end
        else:
            pos += 1
    return -1


def _strip_inline_code(line: str) -> str:
    if '`' not in line:
        return line
    out: list[str] = []
    unmatched: set[int] = set()
    i = 0
    n = len(line)
    while i < n:
        if line[i] == '`':
            backslashes = 0
            k = i - 1
            while k >= 0 and line[k] == '\\':
                backslashes += 1
                k -= 1
            if backslashes % 2 == 1:
                out.append(line[i])
                i += 1
                continue
            run_end = i
            while run_end < n and line[run_end] == '`':
                run_end += 1
            tick_len = run_end - i
            if tick_len in unmatched:
                out.append(line[i:run_end])
                i = run_end
                continue
            close_end = _find_closing_backticks(line, run_end, tick_len)
            if close_end != -1:
                out.append(' ' * (close_end - i))
                i = close_end
            else:
                unmatched.add(tick_len)
                out.append(line[i:run_end])
                i = run_end
        else:
            out.append(line[i])
            i += 1
    return ''.join(out)


def extract_wikilinks(text: str) -> list[str]:
    kept_lines: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    in_quote = False
    for line in text.splitlines():
        if fence_char is not None and in_quote and not line.lstrip(' \t').startswith('>'):
            fence_char = None  # The quote ended, and the code block with it.
        if fence_char is not None:
            if _is_closing_fence(line, fence_char, fence_len):
                fence_char = None
            continue
        match = OPENING_FENCE_RE.match(line)
        if match:
            fence = match.group(2)
            info = match.group(3)
            if fence[0] != '`' or '`' not in info:
                fence_char = fence[0]
                fence_len = len(fence)
                in_quote = '>' in match.group(1)
                continue
        kept_lines.append(_strip_inline_code(line))
    return WIKILINK_RE.findall('\n'.join(kept_lines))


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
        for raw in extract_wikilinks(text):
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
