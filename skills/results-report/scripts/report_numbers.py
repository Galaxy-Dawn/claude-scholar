#!/usr/bin/env python3
"""Check whether numbers in a report appear in its source tables."""

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, ROUND_HALF_UP
from pathlib import Path

REPORT_EXTS = {".md", ".tex", ".txt"}
SOURCE_EXTS = {".csv", ".tsv", ".json", ".md", ".txt"}

MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
YEAR = r"(?:19|20)\d{2}"
TEX_UNIT = (
    r"(?:em|ex|pt|mm|cm|in|bp|dd|pc|sp|px|mu"
    r"|\\(?:textwidth|linewidth|columnwidth|textheight|paperwidth|paperheight|baselineskip))"
)
NUM_ATOM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?"
PURE_NUM_RE = re.compile(rf"^(?P<sign>[+\-−])?(?P<body>{NUM_ATOM})(?P<pct>\\?%)?$")
NUMBER_RE = re.compile(
    rf"(?:(?<=\\pm)|(?<![\w.]))"
    rf"(?P<sign>−|(?<![\w.\-−])[+-])?"
    rf"(?P<body>{NUM_ATOM})"
    rf"(?P<pct>\\?%)?"
    rf"(?![\w/]|\.\d|,\d)"
)
UNCERTAINTY_PREFIX_RE = re.compile(r"(?:±|\\pm|[+\-]/[+\-]|[+\-][+\-])[ \t]*\$?[ \t]*$")

CITE_SEG = (
    r"(?:(?:see|e\.g\.?,?|cf\.?)[ \t]+)?"
    r"[A-Z][A-Za-z'’-]*[a-z][A-Za-z'’-]*(?:[ \t]+[A-Z][A-Za-z'’-]+)*"
    r"(?:[ \t]+(?:et[ \t]+al\.?|(?:and|&)[ \t]+[A-Z][A-Za-z'’-]+))?"
    r",?[ \t]+" + YEAR + r"[a-z]?(?:[ \t]*,[ \t]*" + YEAR + r"[a-z]?)*"
    r"(?:[ \t]*,[ \t]*(?:pp?\.?[ \t]*\d+(?:[ \t]*[-–][ \t]*\d+)?|[Ss]ec\.?[ \t]*\d+(?:\.\d+)?))?"
)
REF_LABEL = (
    r"(?i:(?:(?:Supplementary|Extended[ \t]+Data|SI)[ \t]+)?"
    r"(?:Figures?|Figs?\.?|Tables?|Tabs?\.?|Sections?|Secs?\.?|Sects?\.?|"
    r"Equations?|Eqs?\.?|Appendices|Appendix|App\.|Chapters?|Ch\.|"
    r"Algorithms?|Algs?\.?|Theorems?|Lemmas?|Propositions?|Corollaries|Definitions?|Claims?))"
)
REF_CONT = (
    r"(?:[-–]\(?\d+[a-zA-Z]?(?![\w.]|\.\d)\)?"
    r"|(?:,[ \t]*(?:and|&)|,|&|\b(?i:and|to)\b)[ \t]*\(?\d+[a-zA-Z]?(?![\w.]|\.\d)\)?)"
)

SKIP_PATTERNS = [
    # LaTeX layout commands with numeric/dimension args, plus label/ref/cite keys.
    re.compile(
        r"\\(?:vspace|hspace)\*?[ \t]*\{[^{}]*\}"
        r"|\\fontsize[ \t]*\{[^{}]*\}[ \t]*\{[^{}]*\}"
        r"|\\(?:linespread|setlength|addtolength|setcounter|addtocounter)[ \t]*\{[^{}]*\}[ \t]*\{[^{}]*\}"
        r"|\\renewcommand[ \t]*\{[ \t]*\\arraystretch[ \t]*\}[ \t]*\{[^{}]*\}"
        r"|\\(?:vskip|hskip|kern)[ \t]*[+-]?\d+(?:\.\d+)?(?:[ \t]*" + TEX_UNIT + r")?"
        r"|\\includegraphics(?:[ \t]*\[[^\]]*\])?(?:[ \t]*\{[^{}]*\})?"
        r"|\\scalebox[ \t]*\{[^{}]*\}"
        r"|\\resizebox[ \t]*\{[^{}]*\}[ \t]*\{[^{}]*\}"
        r"|\\rule(?:[ \t]*\[[^\]]*\])?[ \t]*\{[^{}]*\}[ \t]*\{[^{}]*\}"
        r"|\\(?:multicolumn|multirow)[ \t]*\{[ \t]*\d+[ \t]*\}"
        r"|\\(?:label|ref|eqref|pageref|autoref|[Cc]ref|cite[a-zA-Z]*)(?:[ \t]*\[[^\]]*\])*[ \t]*\{[^{}]*\}"
    ),
    # Braced or bracketed LaTeX dimensions (e.g. p{2.5cm}, [width=0.85\textwidth], [11pt]).
    re.compile(r"(?<=[{\[=,])[+-]?\d+(?:\.\d+)?" + TEX_UNIT + r"(?=[}\],])"),
    # Dates.
    re.compile(
        r"(?<![\w.])\d{4}[-/](?:0[1-9]|1[0-2])[-/](?:0[1-9]|[12]\d|3[01])(?![\w.])"
        r"|(?<![\w.])\d{4}\.(?:0[1-9]|1[0-2])\.(?:0[1-9]|[12]\d|3[01])(?![\w.])"
        r"|(?<![\w.])(?:0[1-9]|[12]\d|3[01])[./](?:0[1-9]|1[0-2])[./]" + YEAR + r"(?![\w.])"
        r"|(?<![\w.])(?:0?[1-9]|[12]\d|3[01])(?:[ \t]+|-)" + MONTH + r"\.?(?:[ \t]+|-)" + YEAR + r"(?![\w.])"
        r"|(?<![\w.])" + MONTH + r"\.?[ \t]+(?:0?[1-9]|[12]\d|3[01]),?[ \t]+" + YEAR + r"(?![\w.])"
        r"|(?<![\w.])" + MONTH + r"\.?[ \t]+" + YEAR + r"(?![\w.])"
    ),
    # Version strings.
    re.compile(
        r"(?<![\w.])(?:[Vv](?=\d)|(?i:version|ver\.?)[ \t]+)\d+\.\d+(?:\.\d+)*(?:[-+][0-9A-Za-z.-]+)?(?![\w.])"
        r"|(?<![\w.])\d+\.\d+\.\d+(?:\.\d+)*(?:[-+][0-9A-Za-z.-]+)?(?![\w.])"
    ),
    # Figure, table, section, and equation numbers.
    re.compile(
        r"(?<![\w.])" + REF_LABEL
        + r"(?:[ \t]+|(?=\())(?:\(?[ \t]*[SA]\.?[ \t]*\d+(?:\.\d+)*[a-zA-Z]?[ \t]*\)?|\(?[ \t]*\d+(?:\.\d+)*[a-zA-Z]?[ \t]*\)?)"
        + r"(?:" + REF_CONT + r")*"
        + r"|§[ \t]*\d+(?:\.\d+)*[a-zA-Z]?(?![\w.]|\.\d)"
    ),
    # Parenthetical and narrative citation years.
    re.compile(
        r"\([ \t]*" + CITE_SEG + r"(?:[ \t]*;[ \t]*" + CITE_SEG + r")*[ \t]*\)"
        r"|\[[ \t]*" + CITE_SEG + r"(?:[ \t]*;[ \t]*" + CITE_SEG + r")*[ \t]*\]"
        r"|(?<![\w.])(?:[A-Z][A-Za-z'’-]*[a-z][A-Za-z'’-]*(?:[ \t]+(?:et[ \t]+al\.?|(?:and|&)[ \t]+[A-Z][A-Za-z'’-]+))?)"
        r"[ \t]*\([ \t]*" + YEAR + r"[a-z]?(?:[ \t]*,[ \t]*" + YEAR + r"[a-z]?)*[ \t]*\)"
    ),
]


@dataclass(frozen=True)
class NumberHit:
    line: int
    text: str
    value: str
    dec: Decimal
    decimals: int
    sign_matters: bool


@dataclass(frozen=True)
class SourceVal:
    dec: Decimal
    decimals: int
    location: str


def blank_match(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def mask_text(text: str, is_tex: bool = False) -> str:
    if is_tex:
        text = re.sub(
            r"(?<!\\)(?:\\\\)*%[^\n]*",
            lambda m: m.group(0).split("%", 1)[0],
            text,
        )
    lines = text.splitlines(keepends=True)
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() in ("---", "..."):
                lines = ["\n" if ln.endswith("\n") else "" for ln in lines[: idx + 1]] + lines[idx + 1 :]
                break
    fenced, fence_char, fence_len = [], "", 0
    for line in lines:
        stripped = line.rstrip("\r\n")
        if fence_char:
            fenced.append("\n" if line.endswith("\n") else "")
            if re.match(rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", stripped):
                fence_char, fence_len = "", 0
            continue
        open_m = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", stripped)
        if open_m and not (open_m.group(1)[0] == "`" and "`" in open_m.group(2)):
            fence_char, fence_len = open_m.group(1)[0], len(open_m.group(1))
            fenced.append("\n" if line.endswith("\n") else "")
        else:
            fenced.append(line)
    masked = "".join(fenced)
    for pattern in SKIP_PATTERNS:
        masked = pattern.sub(blank_match, masked)
    return masked


def trim_line(text: str, limit: int = 120) -> str:
    stripped = text.strip()
    return stripped if len(stripped) <= limit else stripped[: limit - 3].rstrip() + "..."


def make_number(sign: str, body: str, pct: str) -> tuple[str, Decimal, int]:
    norm_sign = "-" if sign == "−" else sign
    clean_body = body.replace(",", "")
    dec = Decimal(f"{norm_sign}{clean_body}")
    return f"{norm_sign}{clean_body}{'%' if pct else ''}", dec, max(0, -dec.as_tuple().exponent)


def extract_line_numbers(
    masked_line: str, line_no: int, display_text: str, include_integers: bool
) -> list[NumberHit]:
    hits = []
    for match in NUMBER_RE.finditer(masked_line):
        body = match.group("body")
        if not include_integers and "." not in body and "e" not in body.lower():
            continue
        value, dec, decimals = make_number(match.group("sign") or "", body, match.group("pct") or "")
        sign_matters = not bool(UNCERTAINTY_PREFIX_RE.search(masked_line[: match.start()]))
        hits.append(NumberHit(line_no, display_text, value, dec, decimals, sign_matters))
    return hits


def validate_ext(path: Path, allowed: set[str], role: str) -> str:
    ext = path.suffix.lower()
    if ext not in allowed:
        raise ValueError(f"Unsupported {role} file type ({ext or 'none'}): {path}")
    return ext


def extract_report(path: Path, include_integers: bool) -> list[NumberHit]:
    ext = validate_ext(path, REPORT_EXTS, "report")
    raw = path.read_text(encoding="utf-8-sig")
    orig_lines = raw.splitlines()
    masked_lines = mask_text(raw, is_tex=(ext == ".tex")).splitlines()
    hits = []
    for idx, (orig, masked) in enumerate(zip(orig_lines, masked_lines), start=1):
        hits.extend(extract_line_numbers(masked, idx, trim_line(orig), include_integers))
    return hits


def parse_cell_or_string(text: str, location: str) -> list[SourceVal]:
    stripped = text.strip()
    if not stripped:
        return []
    pure = PURE_NUM_RE.match(stripped)
    if pure:
        _, dec, decimals = make_number(pure.group("sign") or "", pure.group("body"), pure.group("pct") or "")
        return [SourceVal(dec, decimals, location)]
    masked = mask_text(stripped, is_tex=False)
    return [
        SourceVal(hit.dec, hit.decimals, location)
        for hit in extract_line_numbers(masked, 1, stripped, include_integers=True)
    ]


def walk_json(node, pointer: str, label: str, out: list[SourceVal]) -> None:
    location = f"{label}:{pointer}"
    if isinstance(node, Decimal):
        if node.is_finite():
            out.append(SourceVal(node, max(0, -node.as_tuple().exponent), location))
    elif isinstance(node, str):
        out.extend(parse_cell_or_string(node, location))
    elif isinstance(node, dict):
        for key, value in node.items():
            token = str(key).replace("~", "~0").replace("/", "~1")
            walk_json(value, f"{pointer}/{token}", label, out)
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            walk_json(item, f"{pointer}/{idx}", label, out)


def load_source(path: Path) -> list[SourceVal]:
    ext = validate_ext(path, SOURCE_EXTS, "source")
    label = str(path)
    text = path.read_text(encoding="utf-8-sig")
    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        out = []
        for row_idx, row in enumerate(csv.reader(text.splitlines(), delimiter=delim), start=1):
            for col_idx, cell in enumerate(row, start=1):
                out.extend(parse_cell_or_string(cell, f"{label}:{row_idx},{col_idx}"))
        return out
    if ext == ".json":
        try:
            data = json.loads(text, parse_float=Decimal, parse_int=Decimal)
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON in {path}: {error}") from error
        out: list[SourceVal] = []
        walk_json(data, "", label, out)
        return out
    masked_lines = mask_text(text, is_tex=False).splitlines()
    out = []
    for idx, masked in enumerate(masked_lines, start=1):
        for hit in extract_line_numbers(masked, idx, masked.strip(), include_integers=True):
            out.append(SourceVal(hit.dec, hit.decimals, f"{label}:{idx}"))
    return out


def values_match(hit: NumberHit, src: SourceVal, factor: Decimal) -> bool:
    if src.decimals < hit.decimals:
        return False
    scaled = src.dec * factor
    quantum = Decimal(1).scaleb(-hit.decimals)
    candidate = scaled if hit.sign_matters else abs(scaled)
    target = hit.dec if hit.sign_matters else abs(hit.dec)
    for mode in (ROUND_HALF_UP, ROUND_HALF_EVEN):
        try:
            if candidate.quantize(quantum, rounding=mode) == target:
                return True
        except InvalidOperation:
            continue
    return False


def trace_number(hit: NumberHit, sources: list[SourceVal]) -> tuple[str, str | None]:
    for src in sources:
        if values_match(hit, src, Decimal(1)):
            return "traced", src.location
    for factor, tag in ((Decimal(100), "x100"), (Decimal("0.01"), "/100")):
        for src in sources:
            if values_match(hit, src, factor):
                return "scaled", f"{src.location} ({tag})"
    return "untraced", None


def run_check(report_path: Path, source_paths: list[Path], include_integers: bool) -> dict:
    hits = extract_report(report_path, include_integers)
    sources = [item for src_path in source_paths for item in load_source(src_path)]
    numbers = []
    counts = {"total": 0, "traced": 0, "scaled": 0, "untraced": 0}
    for hit in hits:
        status, source = trace_number(hit, sources)
        counts["total"] += 1
        counts[status] += 1
        numbers.append({
            "line": hit.line,
            "text": hit.text,
            "value": hit.value,
            "status": status,
            "source": source,
        })
    overall = "untraced" if (counts["untraced"] or counts["scaled"]) else "all_traced"
    return {"status": overall, "numbers": numbers, "counts": counts, "derived_values": "not_checked"}


def format_text(result: dict, report_path: Path) -> str:
    counts = result["counts"]
    lines = [
        f"Report: {report_path}",
        f"Checked: {counts['total']} (traced: {counts['traced']}, "
        f"scaled: {counts['scaled']}, untraced: {counts['untraced']})",
    ]
    flagged = [item for item in result["numbers"] if item["status"] != "traced"]
    if not flagged:
        lines.append("All checked numbers traced." if counts["total"] else "No checked numbers found.")
        return "\n".join(lines)
    lines.append("")
    for item in flagged:
        detail = f"{item['status']} -> {item['source']}" if item["source"] else item["status"]
        lines.append(f"  line {item['line']}: {item['value']} [{detail}] | {item['text']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check_cmd = sub.add_parser("check", help="Check numbers in a report against source files")
    check_cmd.add_argument("report", type=Path, help="Report file (.md, .tex, .txt)")
    check_cmd.add_argument(
        "--source", dest="sources", action="append", required=True, type=Path,
        help="Source table or text file (.csv, .tsv, .json, .md, .txt); repeatable",
    )
    check_cmd.add_argument("--integers", action="store_true", help="Also check integer values")
    check_cmd.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)
    try:
        result = run_check(args.report, args.sources, args.integers)
    except (OSError, ValueError, csv.Error) as error:
        if args.as_json:
            print(json.dumps({"status": "error", "error": str(error)}))
        else:
            print(f"Error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2) if args.as_json else format_text(result, args.report))
    return 1 if result["status"] == "untraced" else 0


if __name__ == "__main__":
    sys.exit(main())
