#!/usr/bin/env python3
"""Check LaTeX labels, cross-references, float environments and graphics without compiling."""

import argparse
import fnmatch
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

SINGLE_REF_COMMANDS = frozenset({
    "ref", "eqref", "pageref", "autoref", "nameref", "cref", "Cref", "labelcref",
})
RANGE_REF_COMMANDS = frozenset({"crefrange", "Crefrange"})
TOP_FLOATS = frozenset({"figure", "figure*", "table", "table*", "wrapfigure"})
SUB_FLOATS = frozenset({"subfigure"})
VERBATIM_ENVS = frozenset({"verbatim", "verbatim*", "lstlisting", "minted", "comment"})
VERBATIM_END_RE = {
    env: re.compile(rf"\\end\s*\{{\s*{re.escape(env)}\s*\}}")
    for env in VERBATIM_ENVS
}
GRAPHIC_EXTENSIONS = ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg")
DEFAULT_IGNORE_GRAPHICS = ("example-image*",)
MACRO_BODY_COMMANDS = frozenset({
    "newcommand", "renewcommand", "providecommand", "DeclareRobustCommand", "DeclareMathOperator",
})
ENV_DEF_COMMANDS = frozenset({"newenvironment", "renewenvironment"})
DEF_COMMANDS = frozenset({"def", "gdef", "edef", "xdef"})
NON_IF_COMMANDS = frozenset({"iff", "ifthenelse", "ifoot", "ifdef", "ifdefs"})
FINDING_ORDER = (
    "undefined-ref",
    "duplicate-label",
    "missing-caption",
    "missing-label",
    "unreferenced-float",
    "missing-graphic",
)


class CheckError(Exception):
    """Raised when input cannot be checked (missing/unreadable file, outside path, cycle)."""


@dataclass
class RefUsage:
    file: str
    line: int
    key: str
    command: str


@dataclass
class GraphicRef:
    file: str
    line: int
    path: str


@dataclass
class FloatRecord:
    env: str
    file: str
    line: int
    has_caption: bool = False
    labels: list = field(default_factory=list)
    sublabels: list = field(default_factory=list)


@dataclass
class SubFloat:
    parent: FloatRecord


@dataclass
class ScanState:
    root_dir: Path
    ignore_graphics: tuple
    files: list = field(default_factory=list)
    visited: set = field(default_factory=set)
    labels: dict = field(default_factory=lambda: defaultdict(list))
    refs: list = field(default_factory=list)
    graphics: list = field(default_factory=list)
    graphics_paths: list = field(default_factory=list)
    floats: list = field(default_factory=list)
    float_stack: list = field(default_factory=list)


def skip_star(text, i):
    if i < len(text) and text[i] == "*":
        return i + 1, True
    return i, False


def skip_ws_and_comments(text, i, line):
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch.isspace():
            i += 1
        elif ch == "%":
            nl = text.find("\n", i)
            i = n if nl == -1 else nl
        else:
            break
    return i, line


def skip_verb(text, i, line):
    n = len(text)
    i, _ = skip_star(text, i)
    if i < n and text[i] != "\n" and not text[i].isalpha():
        delim = text[i]
        end = text.find(delim, i + 1)
        nl = text.find("\n", i + 1)
        if end != -1 and (nl == -1 or end < nl):
            return end + 1, line
        return n if nl == -1 else nl, line
    return i, line


def read_control_word(text, i, allow_at=False):
    n = len(text)
    if i >= n or text[i] != "\\" or i + 1 >= n or not text[i + 1].isalpha():
        return None
    j = i + 1
    while j < n and text[j].isascii() and (text[j].isalpha() or (allow_at and text[j] == "@")):
        j += 1
    return text[i + 1 : j], j


def read_balanced(text, i, line, open_ch, close_ch):
    n = len(text)
    if i >= n or text[i] != open_ch:
        return None
    open_line = line
    start = i + 1
    depth = 1
    i += 1
    while i < n and depth > 0:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch == "%":
            nl = text.find("\n", i)
            i = n if nl == -1 else nl
        elif ch == "\\":
            if text[i + 1 : i + 5] == "verb" and (i + 5 >= n or not text[i + 5].isalpha()):
                i, line = skip_verb(text, i + 5, line)
            elif i + 1 < n and text[i + 1] != "\n":
                i += 2
            else:
                i += 1
        elif ch == open_ch:
            depth += 1
            i += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1, line, open_line
            i += 1
        else:
            i += 1
    return text[start:n], n, line, open_line


def read_group(text, i, line, open_ch, close_ch):
    i, line = skip_ws_and_comments(text, i, line)
    return read_balanced(text, i, line, open_ch, close_ch)


def read_optional_args(text, i, line):
    while True:
        res = read_group(text, i, line, "[", "]")
        if res is None:
            return i, line
        _, i, line, _ = res


def skip_macro_target(text, i, line):
    res = read_group(text, i, line, "{", "}")
    if res is not None:
        return res[1], res[2]
    cw = read_control_word(text, i)
    if cw is not None:
        return cw[1], line
    if i < len(text) and text[i] == "\\":
        return min(len(text), i + (1 if i + 1 < len(text) and text[i + 1] == "\n" else 2)), line
    return i, line


def skip_macro_def(text, i, line, cmd):
    n = len(text)
    i, _ = skip_star(text, i)
    i, line = skip_ws_and_comments(text, i, line)
    i, line = skip_macro_target(text, i, line)
    if cmd in DEF_COMMANDS:
        while i < n and text[i] != "{":
            ch = text[i]
            if ch == "\n":
                line += 1
                i += 1
            elif ch == "%":
                nl = text.find("\n", i)
                i = n if nl == -1 else nl
            elif ch == "\\":
                i += 1 if i + 1 < n and text[i + 1] == "\n" else 2
            else:
                i += 1
    elif cmd != "DeclareMathOperator":
        for _ in range(2):
            res = read_group(text, i, line, "[", "]")
            if res is None:
                break
            _, i, line, _ = res

    for _ in range(2 if cmd in ENV_DEF_COMMANDS else 1):
        res = read_group(text, i, line, "{", "}")
        if res is None:
            break
        _, i, line, _ = res
    return i, line


def skip_iffalse(text, i, line):
    n = len(text)
    depth = 1
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch == "%":
            nl = text.find("\n", i)
            i = n if nl == -1 else nl
        elif ch == "\\":
            cw = read_control_word(text, i, allow_at=True)
            if cw is not None:
                inner, i = cw
                if inner == "fi":
                    depth -= 1
                    if depth == 0:
                        return i, line
                elif inner.startswith("if") and inner not in NON_IF_COMMANDS:
                    depth += 1
            else:
                i += 1 if i + 1 < n and text[i + 1] == "\n" else 2
        else:
            i += 1
    return i, line


def read_input_target(text, i, line):
    i, line = skip_ws_and_comments(text, i, line)
    if i < len(text) and text[i] == "{":
        return read_balanced(text, i, line, "{", "}")
    n = len(text)
    if i >= n or text[i] == "\\" or text[i] in "%{}#":
        return None
    start = i
    while i < n and not text[i].isspace() and text[i] not in "%{}#\\":
        i += 1
    return (text[start:i], i, line, start) if i > start else None


def split_csv_items(raw, start_line):
    items = []
    seg_start = 0
    seg_line = None
    cur_line = start_line
    idx = 0
    n = len(raw)
    while idx < n:
        ch = raw[idx]
        if ch == "\\" and idx + 1 < n and raw[idx + 1] != "\n":
            if seg_line is None and not ch.isspace():
                seg_line = cur_line
            idx += 2
            continue
        if ch == "\n":
            cur_line += 1
        elif ch == ",":
            piece = raw[seg_start:idx].strip()
            if piece:
                items.append((piece, seg_line if seg_line is not None else cur_line))
            seg_start = idx + 1
            seg_line = None
        elif seg_line is None and not ch.isspace():
            seg_line = cur_line
        idx += 1
    tail = raw[seg_start:].strip()
    if tail:
        items.append((tail, seg_line if seg_line is not None else cur_line))
    return items


def parse_graphicspath(raw):
    dirs = []
    i = 0
    line = 1
    while i < len(raw):
        res = read_group(raw, i, line, "{", "}")
        if res is None:
            break
        entry, i, line, _ = res
        if entry.strip():
            dirs.append(entry.strip())
    return dirs


def resolve_include(root_dir, raw_target):
    target = raw_target.strip()
    if not target or "\0" in target:
        raise CheckError(f"Invalid include path: {raw_target!r}")
    direct = (root_dir / target).resolve()
    if not direct.is_relative_to(root_dir):
        raise CheckError(f"Include path resolves outside main directory: {target}")
    candidates = []
    if direct.suffix.lower() != ".tex":
        with_ext = (root_dir / f"{target}.tex").resolve()
        if not with_ext.is_relative_to(root_dir):
            raise CheckError(f"Include path resolves outside main directory: {target}.tex")
        candidates.append(with_ext)
    candidates.append(direct)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    for candidate in candidates:
        if candidate.exists():
            raise CheckError(f"Include path is not a regular file: {target}")
    raise CheckError(f"Included file not found: {target}")


def record_csv_refs(state, rel_path, raw, open_line, cmd):
    for key, item_line in split_csv_items(raw, open_line):
        state.refs.append(RefUsage(file=rel_path, line=item_line, key=key, command=cmd))


def scan_file(path, rel_path, state, include_stack):
    if path in include_stack:
        cycle_start = include_stack.index(path)
        chain = [p.relative_to(state.root_dir).as_posix() for p in (*include_stack[cycle_start:], path)]
        raise CheckError(f"Include cycle detected: {' -> '.join(chain)}")

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise CheckError(f"Cannot read {rel_path}: {error}") from error

    state.visited.add(path)
    state.files.append(rel_path)
    include_stack.append(path)

    i = 0
    n = len(text)
    line = 1
    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch == "%":
            nl = text.find("\n", i)
            i = n if nl == -1 else nl
        elif ch != "\\":
            i += 1
        else:
            cmd_line = line
            cw = read_control_word(text, i)
            if cw is None:
                i += 1 if i + 1 < n and text[i + 1] == "\n" else 2
                continue
            cmd, i = cw

            if cmd == "verb":
                i, line = skip_verb(text, i, line)
            elif cmd == "iffalse":
                i, line = skip_iffalse(text, i, line)
            elif cmd in DEF_COMMANDS or cmd in MACRO_BODY_COMMANDS or cmd in ENV_DEF_COMMANDS:
                i, line = skip_macro_def(text, i, line, cmd)
            elif cmd in ("input", "include", "subfile"):
                res = read_input_target(text, i, line) if cmd == "input" else read_group(text, i, line, "{", "}")
                if res is not None:
                    raw_target, i, line, _ = res
                    target_path = resolve_include(state.root_dir, raw_target)
                    target_rel = target_path.relative_to(state.root_dir).as_posix()
                    scan_file(target_path, target_rel, state, include_stack)
            elif cmd == "begin":
                res = read_group(text, i, line, "{", "}")
                if res is not None:
                    env_name, i, line, _ = res
                    env_name = env_name.strip()
                    if env_name in VERBATIM_ENVS:
                        match = VERBATIM_END_RE[env_name].search(text, i)
                        end = n if match is None else match.end()
                        line += text[i:end].count("\n")
                        i = end
                    elif env_name in TOP_FLOATS:
                        state.float_stack.append(FloatRecord(env=env_name, file=rel_path, line=cmd_line))
                    elif env_name in SUB_FLOATS:
                        if state.float_stack:
                            top = state.float_stack[-1]
                            parent = top.parent if isinstance(top, SubFloat) else top
                            state.float_stack.append(SubFloat(parent=parent))
                        else:
                            state.float_stack.append(FloatRecord(env=env_name, file=rel_path, line=cmd_line))
            elif cmd == "end":
                res = read_group(text, i, line, "{", "}")
                if res is not None:
                    env_name, i, line, _ = res
                    env_name = env_name.strip()
                    if env_name in SUB_FLOATS:
                        if state.float_stack and isinstance(state.float_stack[-1], SubFloat):
                            state.float_stack.pop()
                    elif env_name in TOP_FLOATS:
                        match_idx = next(
                            (idx for idx in range(len(state.float_stack) - 1, -1, -1)
                             if isinstance(state.float_stack[idx], FloatRecord) and state.float_stack[idx].env == env_name),
                            next((idx for idx in range(len(state.float_stack) - 1, -1, -1)
                                  if isinstance(state.float_stack[idx], FloatRecord)), None),
                        )
                        if match_idx is not None:
                            for entry in state.float_stack[match_idx:]:
                                if isinstance(entry, FloatRecord):
                                    state.floats.append(entry)
                            del state.float_stack[match_idx:]
            elif cmd == "caption":
                i, _ = skip_star(text, i)
                if state.float_stack and isinstance(state.float_stack[-1], FloatRecord):
                    state.float_stack[-1].has_caption = True
            elif cmd == "label":
                res = read_group(text, i, line, "{", "}")
                if res is not None:
                    raw_key, i, line, open_line = res
                    key = raw_key.strip()
                    if key:
                        state.labels[key].append((rel_path, open_line))
                        if state.float_stack:
                            top = state.float_stack[-1]
                            if isinstance(top, FloatRecord):
                                top.labels.append((rel_path, open_line, key))
                            elif isinstance(top, SubFloat):
                                top.parent.sublabels.append((rel_path, open_line, key))
            elif cmd in SINGLE_REF_COMMANDS:
                i, _ = skip_star(text, i)
                i, line = read_optional_args(text, i, line)
                res = read_group(text, i, line, "{", "}")
                if res is not None:
                    raw_keys, i, line, open_line = res
                    record_csv_refs(state, rel_path, raw_keys, open_line, cmd)
            elif cmd in RANGE_REF_COMMANDS:
                i, _ = skip_star(text, i)
                for _ in range(2):
                    i, line = read_optional_args(text, i, line)
                    res = read_group(text, i, line, "{", "}")
                    if res is None:
                        break
                    raw_keys, i, line, open_line = res
                    record_csv_refs(state, rel_path, raw_keys, open_line, cmd)
            elif cmd == "includegraphics":
                i, _ = skip_star(text, i)
                i, line = read_optional_args(text, i, line)
                res = read_group(text, i, line, "{", "}")
                if res is not None:
                    raw_path, i, line, open_line = res
                    if raw_path.strip():
                        state.graphics.append(GraphicRef(file=rel_path, line=open_line, path=raw_path.strip()))
            elif cmd == "graphicspath":
                res = read_group(text, i, line, "{", "}")
                if res is not None:
                    raw_dirs, i, line, _ = res
                    state.graphics_paths.extend(parse_graphicspath(raw_dirs))

    include_stack.pop()
    if not include_stack:
        for entry in state.float_stack:
            if isinstance(entry, FloatRecord):
                state.floats.append(entry)
        state.float_stack.clear()


def normalize_graphic_path(raw_path):
    norm = raw_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def is_ignored_graphic(raw_path, patterns):
    norm = normalize_graphic_path(raw_path)
    name = PurePosixPath(norm).name
    for pat in patterns:
        clean_pat = pat.replace("\\", "/")
        while clean_pat.startswith("./"):
            clean_pat = clean_pat[2:]
        if fnmatch.fnmatchcase(norm, clean_pat):
            return True
        if "/" not in clean_pat and fnmatch.fnmatchcase(name, clean_pat):
            return True
    return False


def graphic_exists(search_dirs, raw_path):
    norm = normalize_graphic_path(raw_path)
    return any(
        (base / f"{norm}{ext}").is_file()
        for base in search_dirs
        for ext in GRAPHIC_EXTENSIONS
    )


def check_project(main_path, ignore_graphics=()):
    if not main_path.exists():
        raise CheckError(f"Main TeX file not found: {main_path}")
    if not main_path.is_file():
        raise CheckError(f"Main TeX path is not a regular file: {main_path}")

    resolved_main = main_path.resolve()
    root_dir = resolved_main.parent
    rel_main = resolved_main.relative_to(root_dir).as_posix()

    state = ScanState(
        root_dir=root_dir,
        ignore_graphics=(*DEFAULT_IGNORE_GRAPHICS, *ignore_graphics),
    )
    scan_file(resolved_main, rel_main, state, [])

    findings = []
    defined_labels = set(state.labels.keys())
    for ref in state.refs:
        if ref.key not in defined_labels:
            findings.append({
                "kind": "undefined-ref",
                "file": ref.file,
                "line": ref.line,
                "key": ref.key,
                "command": ref.command,
                "message": f"Reference to undefined label '{ref.key}' (\\{ref.command})",
            })

    for key, locations in sorted(state.labels.items()):
        if len(locations) > 1:
            loc_text = ", ".join(f"{f}:{ln}" for f, ln in locations)
            findings.append({
                "kind": "duplicate-label",
                "file": locations[0][0],
                "line": locations[0][1],
                "key": key,
                "locations": [{"file": f, "line": ln} for f, ln in locations],
                "message": f"Duplicate label '{key}' defined at {loc_text}",
            })

    referenced_keys = {ref.key for ref in state.refs}
    for flt in state.floats:
        if not flt.has_caption:
            findings.append({
                "kind": "missing-caption",
                "file": flt.file,
                "line": flt.line,
                "environment": flt.env,
                "message": f"Float environment '{flt.env}' has no \\caption",
            })
        if not flt.labels:
            findings.append({
                "kind": "missing-label",
                "file": flt.file,
                "line": flt.line,
                "environment": flt.env,
                "message": f"Float environment '{flt.env}' has no \\label",
            })
            if flt.sublabels and not any(k in referenced_keys for _, _, k in flt.sublabels):
                sub_file, sub_line, sub_key = flt.sublabels[0]
                findings.append({
                    "kind": "unreferenced-float",
                    "file": sub_file,
                    "line": sub_line,
                    "environment": flt.env,
                    "key": sub_key,
                    "message": f"Float label '{sub_key}' in '{flt.env}' is never referenced",
                })
        else:
            for lbl_file, lbl_line, lbl_key in flt.labels:
                if lbl_key not in referenced_keys:
                    findings.append({
                        "kind": "unreferenced-float",
                        "file": lbl_file,
                        "line": lbl_line,
                        "environment": flt.env,
                        "key": lbl_key,
                        "message": f"Float label '{lbl_key}' in '{flt.env}' is never referenced",
                    })

    search_dirs = [root_dir]
    for gdir in state.graphics_paths:
        candidate = root_dir / gdir
        if candidate not in search_dirs:
            search_dirs.append(candidate)

    for gfx in state.graphics:
        if not is_ignored_graphic(gfx.path, state.ignore_graphics) and not graphic_exists(search_dirs, gfx.path):
            findings.append({
                "kind": "missing-graphic",
                "file": gfx.file,
                "line": gfx.line,
                "path": gfx.path,
                "message": f"Graphic file not found: '{gfx.path}'",
            })

    order_rank = {kind: idx for idx, kind in enumerate(FINDING_ORDER)}
    findings.sort(
        key=lambda item: (
            order_rank.get(item["kind"], len(FINDING_ORDER)),
            item["file"],
            item["line"],
            item.get("key", item.get("path", "")),
        )
    )
    return {
        "status": "findings" if findings else "clean",
        "findings": findings,
        "files": state.files,
        "citations_checked": False,
        "compiled": False,
    }


def format_text_report(result):
    findings = result["findings"]
    file_count = len(result["files"])
    file_word = "file" if file_count == 1 else "files"
    if not findings:
        return f"OK: checked {file_count} {file_word} ({', '.join(result['files'])}); no issues found."

    grouped = defaultdict(list)
    for item in findings:
        grouped[item["kind"]].append(item)

    lines = []
    for kind in FINDING_ORDER:
        items = grouped.get(kind)
        if not items:
            continue
        lines.append(f"{kind} ({len(items)}):")
        for item in items:
            lines.append(f"  {item['file']}:{item['line']}: {item['message']}")

    finding_word = "finding" if len(findings) == 1 else "findings"
    lines.append("")
    lines.append(
        f"{len(findings)} {finding_word} across {file_count} {file_word} "
        "(citations not checked; LaTeX not compiled)."
    )
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Check LaTeX labels, cross-references, floats and graphics without compiling."
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)
    check_parser = subparsers.add_parser("check", help="Check a main TeX file and its included TeX sources.")
    check_parser.add_argument("main", type=Path, help="Path to main .tex file")
    check_parser.add_argument(
        "--ignore-graphics",
        action="append",
        nargs="+",
        metavar="PATTERN",
        default=[],
        help="Glob pattern(s) of graphic paths to ignore in addition to example-image*",
    )
    check_parser.add_argument("--json", action="store_true", help="Print machine-readable JSON output")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    patterns = [pat for group in args.ignore_graphics for pat in group]
    try:
        result = check_project(args.main, ignore_graphics=patterns)
    except CheckError as error:
        if args.json:
            print(json.dumps({
                "status": "error",
                "error": str(error),
                "findings": [],
                "files": [],
                "citations_checked": False,
                "compiled": False,
            }, indent=2))
        else:
            print(f"error: {error}", file=sys.stderr)
        return 2

    print(json.dumps(result, indent=2) if args.json else format_text_report(result))
    return 1 if result["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
