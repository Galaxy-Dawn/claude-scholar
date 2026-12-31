#!/usr/bin/env python3
"""Check exported paper figure files (SVG, PNG, PDF) and captions before delivery."""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import struct
import sys
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Character advance width classes (as fractions of font size), measured against
# DejaVu Sans / Serif / STIX metrics via matplotlib's bundled fonts.
NARROW_CHARS = frozenset("ijlIJ.,:;'!|()[]/")
WIDE_CHARS = frozenset("mwMW@%&+=<>~\u2212")
WIDTH_FACTORS = {
    "space": 0.32,
    "narrow": 0.32,
    "digit": 0.64,
    "lower": 0.60,
    "upper": 0.68,
    "wide": 0.90,
    "other": 0.60,
}

TEXT_ASCENT = 0.8
TEXT_HEIGHT = 1.0
OVERLAP_THRESHOLD = 0.20
MIN_PATHS_FOR_NO_TEXT = 5
DPI_TOLERANCE = 0.05
PT_TOLERANCE = 1e-3

UNIT_TO_PT = {
    "pt": 1.0,
    "px": 0.75,
    "in": 72.0,
    "mm": 72.0 / 25.4,
    "cm": 72.0 / 2.54,
    "": 0.75,
}

NUMBER_RE = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
LENGTH_RE = re.compile(rf"^\s*({NUMBER_RE})\s*(pt|px|in|mm|cm)?\s*$", re.IGNORECASE)
TRANSFORM_CALL_RE = re.compile(r"([A-Za-z]+)\s*\(([^)]*)\)")
FLOAT_RE = re.compile(NUMBER_RE)
CSS_FONT_SIZE_TOKEN_RE = re.compile(
    rf"^({NUMBER_RE})(pt|px|in|mm|cm)?(?:/[^\s,]+)?$",
    re.IGNORECASE,
)
CSS_FONT_WEIGHT_TOKENS = frozenset({"bold", "bolder", "100", "200", "300", "400", "500", "600", "700", "800", "900"})

SVG_SKIP_TAGS = frozenset({"defs", "clipPath", "mask", "metadata", "title", "desc", "style", "script"})

PANEL_TEXT_RE = re.compile(r"^\(\s*([a-hA-H])\s*\)$|^([a-hA-H])[).]?$")
PANEL_LETTERS = "abcdefgh"

# Caption parsing patterns.
CAPTION_PAREN_RANGE_RE = re.compile(
    r"(?<![A-Za-z0-9_])\(\s*([a-hA-H])\s*\)\s*(?:[–—]|--?|-)\s*\(\s*([a-hA-H])\s*\)"
)
CAPTION_PAREN_TO_RE = re.compile(
    r"(?<![A-Za-z0-9_])\(\s*([a-hA-H])\s*\)\s+(?:to|through)\s+\(\s*([a-hA-H])\s*\)",
    re.IGNORECASE,
)
CAPTION_PAREN_GROUP_RE = re.compile(r"(?<![A-Za-z0-9_])\(([^()]{1,40})\)")
CAPTION_RIGHT_PAREN_RE = re.compile(r"(?<![A-Za-z0-9_])([a-hA-H])\)(?=\s|$|[,.;:!?])")
CAPTION_MD_BOLD_RE = re.compile(r"\*\*\s*(?:\(\s*([a-hA-H])\s*\)|([a-hA-H])[).]?)\s*\*\*")
CAPTION_TEX_BOLD_RE = re.compile(r"\\textbf\s*\{\s*(?:\(\s*([a-hA-H])\s*\)|([a-hA-H])[).]?)\s*\}")
CAPTION_PANEL_WORD_RE = re.compile(
    r"\b[Pp]anels?\s+("
    r"(?:\([^()]{1,30}\)|[a-hA-H](?![A-Za-z0-9_]))"
    r"(?:\s*(?:[–—]|--?|-|,|;|&|\band\b|\bor\b|\bto\b|\bthrough\b)\s*"
    r"(?:\([^()]{1,30}\)|[a-hA-H](?![A-Za-z0-9_])))*)",
    re.IGNORECASE,
)

PLACEHOLDER_PATTERNS = [
    ("TODO", re.compile(r"\bTODO\b", re.IGNORECASE)),
    ("TBD", re.compile(r"\bTBD\b", re.IGNORECASE)),
    ("XX", re.compile(r"(?<![A-Za-z0-9_])X{2,}(?![A-Za-z0-9_])")),
    ("??", re.compile(r"\?\?")),
    ("[citation needed]", re.compile(r"\[\s*citation\s+needed\s*\]", re.IGNORECASE)),
    ("Lorem ipsum", re.compile(r"\bLorem\s+ipsum\b", re.IGNORECASE)),
    ("template slot", re.compile(r"(?<![A-Za-z0-9_])<([A-Za-z](?:[A-Za-z0-9 _-]{0,39}[A-Za-z0-9_-])?)>(?![A-Za-z0-9_])")),
]
# Lowercase only, so slots such as <N> or <X> are still reported.
HTML_INLINE_TAGS = {
    "a", "b", "i", "p", "q", "s", "u", "sub", "sup", "br", "em", "strong", "code", "span", "small", "del", "ins", "mark",
}

PDF_PAGE_RE = re.compile(rb"/Type\s*/Page(?![A-Za-z])")
PDF_MEDIABOX_RE = re.compile(
    rb"/MediaBox\s*\[\s*("
    + NUMBER_RE.encode("ascii")
    + rb")\s+("
    + NUMBER_RE.encode("ascii")
    + rb")\s+("
    + NUMBER_RE.encode("ascii")
    + rb")\s+("
    + NUMBER_RE.encode("ascii")
    + rb")\s*\]"
)


class InputError(Exception):
    """Raised when an input file is missing, unreadable, or invalid."""

    def __init__(self, file_label: str, check: str, message: str) -> None:
        super().__init__(message)
        self.file_label = file_label
        self.check = check
        self.message = message


@dataclass
class TextStyle:
    font_size_user: float
    font_weight: str = "normal"
    text_anchor: str = "start"


@dataclass
class TextItem:
    text: str
    x0: float  # SVG user units
    y0: float
    x1: float
    y1: float
    font_size_pt: float
    is_bold: bool


def char_width_factor(ch: str) -> float:
    if ch in (" ", "\u00a0"):
        return WIDTH_FACTORS["space"]
    if ch in NARROW_CHARS:
        return WIDTH_FACTORS["narrow"]
    if ch in WIDE_CHARS:
        return WIDTH_FACTORS["wide"]
    if "0" <= ch <= "9":
        return WIDTH_FACTORS["digit"]
    if "a" <= ch <= "z":
        return WIDTH_FACTORS["lower"]
    if "A" <= ch <= "Z":
        return WIDTH_FACTORS["upper"]
    return WIDTH_FACTORS["other"]


def estimate_text_width(text: str, font_size: float) -> float:
    return sum(char_width_factor(ch) for ch in text) * font_size


def is_bold_weight(weight: str | None) -> bool:
    if not weight:
        return False
    val = weight.strip().lower()
    if val in ("bold", "bolder"):
        return True
    try:
        return int(val) >= 600
    except ValueError:
        return False


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_length_to_pt(raw: str | None) -> float | None:
    if not raw:
        return None
    match = LENGTH_RE.match(raw)
    if not match:
        return None
    value = float(match.group(1))
    unit = (match.group(2) or "").lower()
    return value * UNIT_TO_PT[unit]


def parse_user_length(raw: str | None, pt_per_user: float, default_pt: float | None = None) -> float | None:
    if raw is None:
        return default_pt
    match = LENGTH_RE.match(raw)
    if not match:
        return default_pt
    value = float(match.group(1))
    unit = (match.group(2) or "").lower()
    if unit in ("", "px"):
        return value
    return (value * UNIT_TO_PT[unit]) / pt_per_user


def parse_first_coord(raw: str | None, default: float = 0.0) -> float:
    if not raw:
        return default
    match = FLOAT_RE.search(raw)
    if not match:
        return default
    return float(match.group(0))


def parse_style_dict(style_attr: str | None) -> dict[str, str]:
    result: dict[str, str] = {}
    if not style_attr:
        return result
    for part in style_attr.split(";"):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key:
            result[key] = value
    return result


def parse_css_font_shorthand(shorthand: str, pt_per_user: float) -> tuple[float | None, str | None]:
    # Strip font-family list after the first comma so numeric family names are not scanned.
    head = shorthand.split(",", 1)[0]
    tokens = head.split()
    size_user: float | None = None
    weight: str | None = None
    size_index = -1
    for idx, token in enumerate(tokens):
        if token.lower() in CSS_FONT_WEIGHT_TOKENS:
            continue
        match = CSS_FONT_SIZE_TOKEN_RE.match(token)
        if match:
            parsed = parse_user_length(match.group(1) + (match.group(2) or ""), pt_per_user=pt_per_user)
            if parsed is not None and parsed > 0:
                size_user = parsed
                size_index = idx
                break
    if size_user is None:
        return None, None
    for token in tokens[:size_index]:
        if token.lower() in CSS_FONT_WEIGHT_TOKENS:
            weight = token.lower()
    return size_user, weight


def merge_element_style(parent: TextStyle, elem: ET.Element, pt_per_user: float) -> tuple[TextStyle, bool]:
    props: dict[str, str] = {}
    for key in ("font-size", "font-weight", "text-anchor", "font", "display"):
        if key in elem.attrib:
            props[key] = elem.attrib[key].strip()
    inline = parse_style_dict(elem.attrib.get("style"))
    props.update(inline)

    hidden = props.get("display", "").lower() == "none"

    font_size_user = parent.font_size_user
    font_weight = parent.font_weight
    text_anchor = parent.text_anchor

    if "font" in props:
        shorthand_size, shorthand_weight = parse_css_font_shorthand(props["font"], pt_per_user)
        if shorthand_size is not None:
            font_size_user = shorthand_size
            font_weight = shorthand_weight or "normal"

    if "font-size" in props:
        parsed_size = parse_user_length(props["font-size"], pt_per_user, None)
        if parsed_size is not None and parsed_size > 0:
            font_size_user = parsed_size

    if "font-weight" in props:
        font_weight = props["font-weight"].lower()

    if "text-anchor" in props:
        anchor = props["text-anchor"].lower()
        if anchor in ("start", "middle", "end"):
            text_anchor = anchor

    return TextStyle(font_size_user=font_size_user, font_weight=font_weight, text_anchor=text_anchor), hidden


def mat_identity() -> tuple[float, float, float, float, float, float]:
    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(
    m1: tuple[float, float, float, float, float, float],
    m2: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float, float, float]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def mat_apply(m: tuple[float, float, float, float, float, float], x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def parse_transform(attr: str | None) -> tuple[float, float, float, float, float, float]:
    if not attr:
        return mat_identity()
    ctm = mat_identity()
    for match in TRANSFORM_CALL_RE.finditer(attr):
        name = match.group(1)
        nums = [float(n) for n in FLOAT_RE.findall(match.group(2))]
        op = mat_identity()
        if name == "translate" and len(nums) >= 1:
            tx = nums[0]
            ty = nums[1] if len(nums) >= 2 else 0.0
            op = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif name == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            op = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate" and len(nums) >= 1:
            rad = math.radians(nums[0])
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            rot = (cos_a, sin_a, -sin_a, cos_a, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                op = mat_mul(mat_mul((1.0, 0.0, 0.0, 1.0, cx, cy), rot), (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                op = rot
        elif name == "matrix" and len(nums) == 6:
            op = tuple(nums)  # type: ignore[assignment]
        elif name == "skewX" and len(nums) == 1:
            op = (1.0, 0.0, math.tan(math.radians(nums[0])), 1.0, 0.0, 0.0)
        elif name == "skewY" and len(nums) == 1:
            op = (1.0, math.tan(math.radians(nums[0])), 0.0, 1.0, 0.0, 0.0)
        ctm = mat_mul(ctm, op)
    return ctm


def rect_transformed_bbox(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    ctm: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float]:
    corners = [
        mat_apply(ctm, x0, y0),
        mat_apply(ctm, x1, y0),
        mat_apply(ctm, x1, y1),
        mat_apply(ctm, x0, y1),
    ]
    xs = [p[0] for p in corners]
    ys = [p[1] for p in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def text_local_bbox(text: str, x: float, y: float, font_size: float, anchor: str) -> tuple[float, float, float, float]:
    width = estimate_text_width(text, font_size)
    height = font_size * TEXT_HEIGHT
    ascent = font_size * TEXT_ASCENT
    if anchor == "middle":
        x0, x1 = x - width / 2.0, x + width / 2.0
    elif anchor == "end":
        x0, x1 = x - width, x
    else:
        x0, x1 = x, x + width
    return (x0, y - ascent, x1, y - ascent + height)


def parse_svg_canvas(root: ET.Element) -> tuple[float, float, float, float, float, float]:
    """Return (vb_x, vb_y, vb_w, vb_h, canvas_w_pt, canvas_h_pt)."""
    vb_attr = root.attrib.get("viewBox")
    w_pt = parse_length_to_pt(root.attrib.get("width"))
    h_pt = parse_length_to_pt(root.attrib.get("height"))

    if vb_attr:
        nums = [float(n) for n in FLOAT_RE.findall(vb_attr)]
        if len(nums) != 4 or nums[2] <= 0 or nums[3] <= 0:
            raise InputError("", "invalid-svg", f"invalid SVG viewBox: {vb_attr!r}")
        vb_x, vb_y, vb_w, vb_h = nums
        if w_pt is not None and h_pt is not None and w_pt > 0 and h_pt > 0:
            canvas_w_pt, canvas_h_pt = w_pt, h_pt
        else:
            canvas_w_pt, canvas_h_pt = vb_w * UNIT_TO_PT["px"], vb_h * UNIT_TO_PT["px"]
        return (vb_x, vb_y, vb_w, vb_h, canvas_w_pt, canvas_h_pt)

    if w_pt is not None and h_pt is not None and w_pt > 0 and h_pt > 0:
        # Without viewBox, SVG user coordinates default to CSS px (1 px = 0.75 pt).
        vb_w = w_pt / UNIT_TO_PT["px"]
        vb_h = h_pt / UNIT_TO_PT["px"]
        return (0.0, 0.0, vb_w, vb_h, w_pt, h_pt)

    raise InputError("", "invalid-svg", "SVG is missing both a valid viewBox and width/height dimensions")


def extract_text_item(
    elem: ET.Element,
    style: TextStyle,
    ctm: tuple[float, float, float, float, float, float],
    pt_per_user: float,
) -> TextItem | None:
    children = [ch for ch in elem if local_name(ch.tag) == "tspan"]
    base_x = parse_first_coord(elem.attrib.get("x"), 0.0)
    base_y = parse_first_coord(elem.attrib.get("y"), 0.0)

    if not children:
        raw_text = elem.text or ""
        clean_text = " ".join(raw_text.split())
        if not clean_text:
            return None
        local_box = text_local_bbox(raw_text, base_x, base_y, style.font_size_user, style.text_anchor)
        bx0, by0, bx1, by1 = rect_transformed_bbox(*local_box, ctm)
        if bx1 <= bx0 or by1 <= by0:
            return None
        ctm_scale = math.hypot(ctm[0], ctm[1])
        return TextItem(
            text=clean_text,
            x0=bx0,
            y0=by0,
            x1=bx1,
            y1=by1,
            font_size_pt=style.font_size_user * ctm_scale * pt_per_user,
            is_bold=is_bold_weight(style.font_weight),
        )

    has_positioned_tspan = any(("x" in ch.attrib or "y" in ch.attrib) for ch in children)
    cur_x = base_x
    cur_y = base_y
    runs: list[tuple[str, TextStyle, tuple[float, float, float, float, float, float], float, float]] = []

    if elem.text and (not has_positioned_tspan or elem.text.strip()):
        runs.append((elem.text, style, ctm, cur_x, cur_y))
        cur_x += estimate_text_width(elem.text, style.font_size_user)

    for ch in children:
        ch_style, ch_hidden = merge_element_style(style, ch, pt_per_user)
        if ch_hidden:
            continue
        ch_ctm = mat_mul(ctm, parse_transform(ch.attrib.get("transform")))
        if "x" in ch.attrib:
            cur_x = parse_first_coord(ch.attrib.get("x"), cur_x)
        if "y" in ch.attrib:
            cur_y = parse_first_coord(ch.attrib.get("y"), cur_y)
        if "dx" in ch.attrib:
            cur_x += parse_first_coord(ch.attrib.get("dx"), 0.0)
        if "dy" in ch.attrib:
            cur_y += parse_first_coord(ch.attrib.get("dy"), 0.0)

        ch_text = "".join(ch.itertext())
        if ch_text:
            runs.append((ch_text, ch_style, ch_ctm, cur_x, cur_y))
            cur_x += estimate_text_width(ch_text, ch_style.font_size_user)

        if ch.tail and (not has_positioned_tspan or ch.tail.strip()):
            runs.append((ch.tail, style, ctm, cur_x, cur_y))
            cur_x += estimate_text_width(ch.tail, style.font_size_user)

    if not runs:
        return None

    combined_text = " ".join("".join(r[0] for r in runs).split())
    if not combined_text:
        return None

    boxes = []
    run_sizes_pt = []
    any_bold = False
    for run_text, run_style, run_ctm, rx, ry in runs:
        if not run_text:
            continue
        rbox = text_local_bbox(run_text, rx, ry, run_style.font_size_user, run_style.text_anchor)
        tbox = rect_transformed_bbox(*rbox, run_ctm)
        if tbox[2] > tbox[0] and tbox[3] > tbox[1]:
            boxes.append(tbox)
        run_scale = math.hypot(run_ctm[0], run_ctm[1])
        run_sizes_pt.append(run_style.font_size_user * run_scale * pt_per_user)
        if is_bold_weight(run_style.font_weight):
            any_bold = True

    if not boxes:
        return None

    return TextItem(
        text=combined_text,
        x0=min(b[0] for b in boxes),
        y0=min(b[1] for b in boxes),
        x1=max(b[2] for b in boxes),
        y1=max(b[3] for b in boxes),
        font_size_pt=max(run_sizes_pt),
        is_bold=any_bold,
    )


def check_svg(
    path: Path,
    display_path: str,
    width_mm: float | None,
    min_font_pt: float,
    margin_pt: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], set[str]]:
    findings: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        raise InputError(display_path, "invalid-svg", f"cannot parse SVG XML: {exc}") from exc

    root = tree.getroot()
    if local_name(root.tag) != "svg":
        raise InputError(display_path, "invalid-svg", f"expected <svg> root element, found <{local_name(root.tag)}>")

    vb_x, vb_y, vb_w, vb_h, canvas_w_pt, canvas_h_pt = parse_svg_canvas(root)
    pt_per_user_x = canvas_w_pt / vb_w
    pt_per_user_y = canvas_h_pt / vb_h
    pt_per_user = pt_per_user_x

    # Convert canvas bounds from user units to pt.
    canvas_left_pt = vb_x * pt_per_user_x
    canvas_top_pt = vb_y * pt_per_user_y
    canvas_right_pt = (vb_x + vb_w) * pt_per_user_x
    canvas_bottom_pt = (vb_y + vb_h) * pt_per_user_y

    default_style = TextStyle(font_size_user=12.0 / pt_per_user)
    texts: list[TextItem] = []
    path_count = 0

    def walk(node: ET.Element, parent_style: TextStyle, parent_ctm: tuple[float, ...], is_root: bool = False) -> None:
        nonlocal path_count
        tag = local_name(node.tag)
        if not is_root and tag in SVG_SKIP_TAGS:
            return
        node_style, hidden = merge_element_style(parent_style, node, pt_per_user)
        if not is_root and hidden:
            return
        node_ctm = mat_mul(parent_ctm, parse_transform(node.attrib.get("transform")))
        if tag == "path":
            path_count += 1
        elif tag == "text":
            item = extract_text_item(node, node_style, node_ctm, pt_per_user)
            if item is not None:
                texts.append(item)
            return
        for child in node:
            walk(child, node_style, node_ctm, is_root=False)

    walk(root, default_style, mat_identity(), is_root=True)

    panels: set[str] = set()
    if not texts and path_count >= MIN_PATHS_FOR_NO_TEXT:
        skipped.append({
            "file": display_path,
            "check": "no-text",
            "reason": (
                "text was exported as paths (svg.fonttype = 'path'); "
                "layout checks skipped — re-export with matplotlib rcParams['svg.fonttype'] = 'none'"
            ),
        })
    elif texts:
        median_size_pt = statistics.median(t.font_size_pt for t in texts)
        for t in texts:
            match = PANEL_TEXT_RE.match(t.text.strip())
            if match:
                letter = (match.group(1) or match.group(2)).lower()
                if t.is_bold or t.font_size_pt >= median_size_pt - PT_TOLERANCE:
                    panels.add(letter)

        font_scale = ((width_mm * 72.0 / 25.4) / canvas_w_pt) if width_mm is not None else None

        for t in texts:
            x0_pt = t.x0 * pt_per_user_x
            y0_pt = t.y0 * pt_per_user_y
            x1_pt = t.x1 * pt_per_user_x
            y1_pt = t.y1 * pt_per_user_y

            clipped_edges: list[str] = []
            if x0_pt < canvas_left_pt - PT_TOLERANCE:
                clipped_edges.append(f"left ({x0_pt:.1f} pt < {canvas_left_pt:.1f} pt)")
            if x1_pt > canvas_right_pt + PT_TOLERANCE:
                clipped_edges.append(f"right ({x1_pt:.1f} pt > {canvas_right_pt:.1f} pt)")
            if y0_pt < canvas_top_pt - PT_TOLERANCE:
                clipped_edges.append(f"top ({y0_pt:.1f} pt < {canvas_top_pt:.1f} pt)")
            if y1_pt > canvas_bottom_pt + PT_TOLERANCE:
                clipped_edges.append(f"bottom ({y1_pt:.1f} pt > {canvas_bottom_pt:.1f} pt)")

            if clipped_edges:
                findings.append({
                    "file": display_path,
                    "check": "clipped-text",
                    "severity": "warning",
                    "detail": f"text {t.text!r} extends past {', '.join(clipped_edges)} edge",
                })
            elif margin_pt > 0:
                nearest = min(
                    x0_pt - canvas_left_pt,
                    canvas_right_pt - x1_pt,
                    y0_pt - canvas_top_pt,
                    canvas_bottom_pt - y1_pt,
                )
                if nearest < margin_pt - PT_TOLERANCE:
                    findings.append({
                        "file": display_path,
                        "check": "near-edge",
                        "severity": "info",
                        "detail": f"text {t.text!r} is within {nearest:.2f} pt of canvas edge (< {margin_pt:g} pt)",
                    })

            if font_scale is not None:
                effective_pt = t.font_size_pt * font_scale
                if effective_pt < min_font_pt - PT_TOLERANCE:
                    findings.append({
                        "file": display_path,
                        "check": "small-font",
                        "severity": "warning",
                        "detail": (
                            f"text {t.text!r} scales to {effective_pt:.2f} pt at {width_mm:g} mm width "
                            f"(< {min_font_pt:g} pt)"
                        ),
                    })

        # Check pairwise text box overlaps.
        for i in range(len(texts)):
            a = texts[i]
            a_area = (a.x1 - a.x0) * (a.y1 - a.y0)
            if a_area <= 0:
                continue
            for j in range(i + 1, len(texts)):
                b = texts[j]
                ix = min(a.x1, b.x1) - max(a.x0, b.x0)
                if ix <= 0:
                    continue
                iy = min(a.y1, b.y1) - max(a.y0, b.y0)
                if iy <= 0:
                    continue
                b_area = (b.x1 - b.x0) * (b.y1 - b.y0)
                smaller = min(a_area, b_area)
                if smaller <= 0:
                    continue
                fraction = (ix * iy) / smaller
                if fraction > OVERLAP_THRESHOLD:
                    findings.append({
                        "file": display_path,
                        "check": "overlap",
                        "severity": "warning",
                        "detail": (
                            f"text {a.text!r} and {b.text!r} overlap by "
                            f"{fraction * 100:.0f}% of the smaller box (> 20%)"
                        ),
                    })

    file_info = {
        "path": display_path,
        "format": "svg",
        "bytes": path.stat().st_size,
        "canvas_width_pt": round(canvas_w_pt, 2),
        "canvas_height_pt": round(canvas_h_pt, 2),
        "text_count": len(texts),
        "panels": sorted(panels),
    }
    return findings, skipped, file_info, panels


def check_png(
    path: Path,
    display_path: str,
    min_dpi: float,
    width_mm: float | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    data = path.read_bytes()

    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise InputError(display_path, "invalid-png", "invalid PNG signature")

    pos = 8
    width_px: int | None = None
    height_px: int | None = None
    dpi_x: float | None = None
    dpi_y: float | None = None
    saw_iend = False

    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk_end = pos + 12 + length
        if chunk_end > len(data):
            raise InputError(display_path, "invalid-png", f"truncated PNG chunk {ctype!r}")
        cdata = data[pos + 8 : pos + 8 + length]
        expected_crc = struct.unpack(">I", data[pos + 8 + length : chunk_end])[0]
        actual_crc = zlib.crc32(ctype + cdata) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise InputError(display_path, "invalid-png", f"CRC mismatch in PNG chunk {ctype!r}")

        if width_px is None:
            if ctype != b"IHDR" or length != 13:
                raise InputError(display_path, "invalid-png", "PNG missing valid IHDR chunk")
            width_px, height_px = struct.unpack(">II", cdata[:8])
            if width_px <= 0 or height_px <= 0:
                raise InputError(display_path, "invalid-png", f"invalid PNG dimensions: {width_px}x{height_px}")
        elif ctype == b"pHYs" and length == 9:
            ppu_x, ppu_y, unit = struct.unpack(">IIB", cdata)
            if unit == 1:
                dpi_x = ppu_x * 0.0254
                dpi_y = ppu_y * 0.0254
        elif ctype == b"IEND":
            saw_iend = True
            break

        pos = chunk_end

    if width_px is None or height_px is None:
        raise InputError(display_path, "invalid-png", "PNG missing IHDR chunk")
    if not saw_iend:
        raise InputError(display_path, "invalid-png", "PNG missing IEND chunk")

    recorded_dpi = min(dpi_x, dpi_y) if (dpi_x is not None and dpi_y is not None) else None
    if recorded_dpi is not None:
        if recorded_dpi < min_dpi - DPI_TOLERANCE:
            if dpi_x is not None and dpi_y is not None and abs(dpi_x - dpi_y) > 0.5:
                detail = f"recorded DPI is {dpi_x:.1f} x {dpi_y:.1f} (< {min_dpi:g})"
            else:
                detail = f"recorded DPI is {recorded_dpi:.1f} (< {min_dpi:g})"
            findings.append({
                "file": display_path,
                "check": "low-dpi",
                "severity": "warning",
                "detail": detail,
            })
    elif width_mm is None:
        skipped.append({
            "file": display_path,
            "check": "png-dpi",
            "reason": "DPI not recorded",
        })

    effective_dpi: float | None = None
    if width_mm is not None:
        effective_dpi = width_px / (width_mm / 25.4)
        if effective_dpi < min_dpi - DPI_TOLERANCE:
            findings.append({
                "file": display_path,
                "check": "low-resolution",
                "severity": "warning",
                "detail": (
                    f"pixel width {width_px} px at {width_mm:g} mm width gives "
                    f"{effective_dpi:.1f} dpi (< {min_dpi:g})"
                ),
            })

    file_info: dict[str, Any] = {
        "path": display_path,
        "format": "png",
        "bytes": len(data),
        "width_px": width_px,
        "height_px": height_px,
        "dpi_x": round(dpi_x, 2) if dpi_x is not None else None,
        "dpi_y": round(dpi_y, 2) if dpi_y is not None else None,
    }
    if effective_dpi is not None:
        file_info["effective_dpi"] = round(effective_dpi, 2)
    return findings, skipped, file_info


def check_pdf(
    path: Path,
    display_path: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    data = path.read_bytes()

    if not data.startswith(b"%PDF-"):
        raise InputError(display_path, "invalid-pdf", "missing %PDF- header")
    if b"%%EOF" not in data[-1024:]:
        raise InputError(display_path, "truncated-pdf", "missing %%EOF trailer near end of PDF file")

    page_count = len(PDF_PAGE_RE.findall(data))
    mb_match = PDF_MEDIABOX_RE.search(data)
    media_box = [float(x) for x in mb_match.groups()] if mb_match else None

    skipped = [
        {
            "file": display_path,
            "check": "pdf-layout",
            "reason": (
                "PDF text layout is not checked with the standard library; "
                "export an SVG copy of the same figure for the layout check"
            ),
        }
    ]
    file_info: dict[str, Any] = {
        "path": display_path,
        "format": "pdf",
        "bytes": len(data),
        "pages": page_count,
        "media_box": media_box,
    }
    return findings, skipped, file_info


def strip_tex_comments(text: str) -> str:
    out_lines: list[str] = []
    for line in text.splitlines():
        cut = len(line)
        i = 0
        while i < len(line):
            if line[i] == "%":
                bs = 0
                j = i - 1
                while j >= 0 and line[j] == "\\":
                    bs += 1
                    j -= 1
                if bs % 2 == 0:
                    cut = i
                    break
            i += 1
        out_lines.append(line[:cut])
    return "\n".join(out_lines)


def extract_tex_captions(text: str) -> str:
    cleaned = strip_tex_comments(text)
    captions: list[str] = []
    idx = 0
    pattern = re.compile(r"\\caption\*?\s*")
    while True:
        match = pattern.search(cleaned, idx)
        if not match:
            break
        pos = match.end()
        # Skip optional short caption argument [...].
        if pos < len(cleaned) and cleaned[pos] == "[":
            depth = 1
            pos += 1
            while pos < len(cleaned) and depth > 0:
                ch = cleaned[pos]
                if ch == "\\" and pos + 1 < len(cleaned):
                    pos += 2
                    continue
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                pos += 1
            while pos < len(cleaned) and cleaned[pos].isspace():
                pos += 1
        if pos < len(cleaned) and cleaned[pos] == "{":
            depth = 1
            start = pos + 1
            pos += 1
            while pos < len(cleaned) and depth > 0:
                ch = cleaned[pos]
                if ch == "\\" and pos + 1 < len(cleaned):
                    pos += 2
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                pos += 1
            if depth == 0:
                captions.append(cleaned[start : pos - 1])
                idx = pos
                continue
        idx = match.end()
    return "\n".join(captions) if captions else cleaned


def expand_panel_range(start_ch: str, end_ch: str) -> set[str]:
    s = start_ch.lower()
    e = end_ch.lower()
    if s not in PANEL_LETTERS or e not in PANEL_LETTERS:
        return set()
    si, ei = ord(s) - ord("a"), ord(e) - ord("a")
    if si <= ei:
        return {chr(ord("a") + k) for k in range(si, ei + 1)}
    return {s, e}


def extract_caption_panels(text: str) -> set[str]:
    panels: set[str] = set()

    # 1. Parenthesized ranges: (a)–(d), (a)-(c), (a) to (c).
    for regex in (CAPTION_PAREN_RANGE_RE, CAPTION_PAREN_TO_RE):
        for m in regex.finditer(text):
            panels.update(expand_panel_range(m.group(1), m.group(2)))

    # 2. Parenthesized lists or ranges: (a), (b), (a–c), (a-c), (a, b), (a and c).
    for m in CAPTION_PAREN_GROUP_RE.finditer(text):
        inner = m.group(1).strip()
        # Split on list separators (comma, semicolon, 'and', '&').
        parts = re.split(r"\s*(?:,|;|&|\band\b)\s*", inner, flags=re.IGNORECASE)
        for part in parts:
            part = part.strip()
            rm = re.fullmatch(r"([a-hA-H])\s*(?:[–—]|--?|-)\s*([a-hA-H])", part)
            if rm:
                panels.update(expand_panel_range(rm.group(1), rm.group(2)))
            else:
                sm = re.fullmatch(r"([a-hA-H])", part)
                if sm:
                    panels.add(sm.group(1).lower())

    # 3. Right-parenthesis labels: a), b).
    for m in CAPTION_RIGHT_PAREN_RE.finditer(text):
        panels.add(m.group(1).lower())

    # 4. Markdown bold and LaTeX \textbf{} panel letters.
    for regex in (CAPTION_MD_BOLD_RE, CAPTION_TEX_BOLD_RE):
        for m in regex.finditer(text):
            letter = (m.group(1) or m.group(2)).lower()
            panels.add(letter)

    # 5. Explicit "Panel a", "panels a and b", "panels a–c", "panels (a) and (b)".
    for m in CAPTION_PANEL_WORD_RE.finditer(text):
        seq = m.group(1)
        # First handle parenthesized ranges inside the sequence.
        for rm in CAPTION_PAREN_RANGE_RE.finditer(seq):
            panels.update(expand_panel_range(rm.group(1), rm.group(2)))
        # Split on list separators (',', ';', '&', 'and', 'or').
        chunks = re.split(r"\s*(?:,|;|&|\band\b|\bor\b)\s*", seq, flags=re.IGNORECASE)
        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue
            rm = re.fullmatch(r"\(?\s*([a-hA-H])\s*\)?\s*(?:[–—]|--?|-|\bto\b|\bthrough\b)\s*\(?\s*([a-hA-H])\s*\)?", chunk, re.IGNORECASE)
            if rm:
                panels.update(expand_panel_range(rm.group(1), rm.group(2)))
                continue
            sm = re.fullmatch(r"\(?\s*([a-hA-H])\s*\)?", chunk)
            if sm:
                panels.add(sm.group(1).lower())

    return panels


def check_caption_text(caption_path: Path, display_path: str) -> tuple[list[dict[str, Any]], set[str], str]:
    try:
        raw = caption_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(display_path, "unreadable-caption", f"cannot read caption as UTF-8: {exc}") from exc

    text = extract_tex_captions(raw) if caption_path.suffix.lower() == ".tex" else raw
    panels = extract_caption_panels(text)

    findings: list[dict[str, Any]] = []
    seen_placeholders: set[tuple[str, str]] = set()
    for label, pattern in PLACEHOLDER_PATTERNS:
        for match in pattern.finditer(text):
            if label == "template slot" and match.group(1) in HTML_INLINE_TAGS:
                continue
            token = match.group(0)
            key = (label, token.lower())
            if key in seen_placeholders:
                continue
            seen_placeholders.add(key)
            findings.append({
                "file": display_path,
                "check": "caption-placeholder",
                "severity": "warning",
                "detail": f"caption contains placeholder {token!r}",
            })

    return findings, panels, text


def parse_required_formats(raw: str) -> list[str]:
    formats: list[str] = []
    for item in raw.split(","):
        ext = item.strip().lower().lstrip(".")
        if not ext or not re.fullmatch(r"[a-z0-9]+", ext):
            raise ValueError(f"invalid format extension in --require-format: {item!r}")
        if ext not in formats:
            formats.append(ext)
    if not formats:
        raise ValueError("--require-format must specify at least one extension")
    return formats


def format_panels(panels: set[str]) -> str:
    return ", ".join(sorted(panels))


def run_checks(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    findings: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    files_info: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    # Validate --newer-than reference files first.
    ref_mtimes: list[tuple[str, int]] = []
    for ref_str in args.newer_than or []:
        ref_path = Path(ref_str)
        try:
            st = ref_path.stat()
        except OSError as exc:
            err = {"file": ref_str, "check": "missing-file", "severity": "error", "detail": f"cannot stat --newer-than file: {exc}"}
            errors.append(err)
            findings.append(err)
            continue
        if not ref_path.is_file():
            err = {"file": ref_str, "check": "unreadable-file", "severity": "error", "detail": "--newer-than path is not a regular file"}
            errors.append(err)
            findings.append(err)
            continue
        ref_mtimes.append((ref_str, st.st_mtime_ns))

    # Inspect caption if provided.
    caption_panels: set[str] = set()
    if args.caption:
        cap_path = Path(args.caption)
        if not cap_path.exists():
            err = {"file": args.caption, "check": "missing-file", "severity": "error", "detail": "caption file does not exist"}
            errors.append(err)
            findings.append(err)
        elif not cap_path.is_file():
            err = {"file": args.caption, "check": "unreadable-caption", "severity": "error", "detail": "caption path is not a regular file"}
            errors.append(err)
            findings.append(err)
        else:
            try:
                cap_findings, caption_panels, _ = check_caption_text(cap_path, args.caption)
                findings.extend(cap_findings)
            except InputError as exc:
                err = {"file": exc.file_label, "check": exc.check, "severity": "error", "detail": exc.message}
                errors.append(err)
                findings.append(err)

    valid_figure_paths: list[tuple[Path, str, int]] = []
    for fig_str in args.figures:
        fig_path = Path(fig_str)
        if not fig_path.exists():
            err = {"file": fig_str, "check": "missing-file", "severity": "error", "detail": "figure file does not exist"}
            errors.append(err)
            findings.append(err)
            continue
        if not fig_path.is_file():
            err = {"file": fig_str, "check": "invalid-file", "severity": "error", "detail": "figure path is not a regular file"}
            errors.append(err)
            findings.append(err)
            continue
        try:
            st = fig_path.stat()
        except OSError as exc:
            err = {"file": fig_str, "check": "unreadable-file", "severity": "error", "detail": str(exc)}
            errors.append(err)
            findings.append(err)
            continue
        if st.st_size == 0:
            err = {"file": fig_str, "check": "empty-file", "severity": "error", "detail": "figure file is empty (0 bytes)"}
            errors.append(err)
            findings.append(err)
            continue
        valid_figure_paths.append((fig_path, fig_str, st.st_mtime_ns))

        # Stale output check against --newer-than references.
        newer_refs = [ref_str for ref_str, ref_ns in ref_mtimes if st.st_mtime_ns < ref_ns]
        if newer_refs:
            findings.append({
                "file": fig_str,
                "check": "stale-output",
                "severity": "warning",
                "detail": f"figure is older than {', '.join(newer_refs)}",
            })

        ext = fig_path.suffix.lower().lstrip(".")
        try:
            if ext == "svg":
                svg_findings, svg_skipped, info, svg_panels = check_svg(
                    fig_path,
                    fig_str,
                    width_mm=args.width_mm,
                    min_font_pt=args.min_font_pt,
                    margin_pt=args.margin_pt,
                )
                findings.extend(svg_findings)
                skipped.extend(svg_skipped)
                files_info.append(info)
                if caption_panels and svg_panels and caption_panels != svg_panels:
                    findings.append({
                        "file": fig_str,
                        "check": "panel-mismatch",
                        "severity": "warning",
                        "detail": (
                            f"caption references panels {format_panels(caption_panels)} "
                            f"but SVG contains panels {format_panels(svg_panels)}"
                        ),
                    })
            elif ext == "png":
                png_findings, png_skipped, info = check_png(
                    fig_path,
                    fig_str,
                    min_dpi=args.min_dpi,
                    width_mm=args.width_mm,
                )
                findings.extend(png_findings)
                skipped.extend(png_skipped)
                files_info.append(info)
            elif ext == "pdf":
                pdf_findings, pdf_skipped, info = check_pdf(fig_path, fig_str)
                findings.extend(pdf_findings)
                skipped.extend(pdf_skipped)
                files_info.append(info)
            else:
                raise InputError(fig_str, "unsupported-format", f"unsupported figure format {fig_path.suffix!r} (expected .svg, .png, or .pdf)")
        except InputError as exc:
            err = {"file": exc.file_label, "check": exc.check, "severity": "error", "detail": exc.message}
            errors.append(err)
            findings.append(err)
        except OSError as exc:
            err = {"file": fig_str, "check": "unreadable-file", "severity": "error", "detail": str(exc)}
            errors.append(err)
            findings.append(err)

    # Check --require-format against given paths and sibling files next to the first valid figure.
    if args.require_format and valid_figure_paths:
        given_exts = {p.suffix.lower().lstrip(".") for p, _, _ in valid_figure_paths}
        first_fig = valid_figure_paths[0][0]
        for req_ext in args.require_format:
            if req_ext in given_exts:
                continue
            sibling = first_fig.parent / f"{first_fig.stem}.{req_ext}"
            try:
                if sibling.is_file() and sibling.stat().st_size > 0:
                    continue
            except OSError:
                pass
            findings.append({
                "file": valid_figure_paths[0][1],
                "check": "missing-format",
                "severity": "warning",
                "detail": f"required format '.{req_ext}' not among given files and not found at '{sibling}'",
            })

    blocking = [f for f in findings if f.get("severity") != "info"]
    if errors:
        status = "error"
        exit_code = 2
    elif blocking:
        status = "findings"
        exit_code = 1
    else:
        status = "clean"
        exit_code = 0

    report: dict[str, Any] = {
        "status": status,
        "findings": findings,
        "skipped": skipped,
        "files": files_info,
        "visual_review": "not_performed",
    }
    if errors:
        report["error"] = "; ".join(f"{e['file']}: {e['check']} ({e['detail']})" for e in errors)
    return report, exit_code


def format_human_report(report: dict[str, Any]) -> str:
    lines: list[str] = [f"Status: {report['status']} (visual review: {report['visual_review']})"]
    if "error" in report:
        lines.append(f"Error: {report['error']}")

    lines.append("")
    findings = report["findings"]
    lines.append(f"Findings ({len(findings)}):")
    if not findings:
        lines.append("  none")
    else:
        for item in findings:
            sev = item.get("severity", "warning")
            lines.append(f"  [{sev}] {item['file']} [{item['check']}]: {item['detail']}")

    lines.append("")
    skipped = report["skipped"]
    lines.append(f"Skipped checks ({len(skipped)}):")
    if not skipped:
        lines.append("  none")
    else:
        for item in skipped:
            lines.append(f"  {item['file']} [{item['check']}]: {item['reason']}")

    lines.append("")
    files = report["files"]
    lines.append(f"Files read ({len(files)}):")
    if not files:
        lines.append("  none")
    else:
        for info in files:
            fmt = info["format"]
            if fmt == "svg":
                panels = ", ".join(info["panels"]) if info["panels"] else "none"
                detail = (
                    f"svg, {info['canvas_width_pt']} x {info['canvas_height_pt']} pt, "
                    f"{info['text_count']} text elements, panels=[{panels}]"
                )
            elif fmt == "png":
                dpi_txt = f"{info['dpi_x']} dpi" if info.get("dpi_x") is not None else "dpi unrecorded"
                if "effective_dpi" in info:
                    dpi_txt += f", {info['effective_dpi']} dpi at target width"
                detail = f"png, {info['width_px']} x {info['height_px']} px, {dpi_txt}"
            elif fmt == "pdf":
                mb = info.get("media_box")
                mb_txt = f", MediaBox={mb}" if mb is not None else ""
                detail = f"pdf, {info['pages']} page(s){mb_txt}"
            else:
                detail = fmt
            lines.append(f"  {info['path']}: {detail}")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Check exported paper figure files (SVG, PNG, PDF) and captions before delivery."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    check_cmd = sub.add_parser("check", help="Inspect one or more exported figure files.")
    check_cmd.add_argument("figures", nargs="+", metavar="FIGURE", help="Paths to .svg, .png, or .pdf figure files.")
    check_cmd.add_argument("--caption", metavar="FILE", help="Caption text, Markdown, or .tex file to cross-check.")
    check_cmd.add_argument(
        "--require-format",
        metavar="EXTS",
        help="Comma-separated figure formats required (e.g. svg,pdf,png).",
    )
    check_cmd.add_argument("--min-dpi", type=float, default=300.0, help="Minimum acceptable PNG DPI (default: 300).")
    check_cmd.add_argument(
        "--width-mm",
        type=float,
        default=None,
        help="Target print width in mm (checks SVG font size and PNG effective DPI).",
    )
    check_cmd.add_argument(
        "--min-font-pt",
        type=float,
        default=5.0,
        help="Minimum acceptable scaled SVG font size in pt when --width-mm is given (default: 5).",
    )
    check_cmd.add_argument(
        "--margin-pt",
        type=float,
        default=1.0,
        help="Info-level near-edge margin warning threshold in pt (default: 1).",
    )
    check_cmd.add_argument(
        "--newer-than",
        nargs="+",
        action="extend",
        default=[],
        metavar="FILE",
        help="Reference script/data file(s) that must not be newer than the figure.",
    )
    check_cmd.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.min_dpi <= 0:
        parser.error("--min-dpi must be > 0")
    if args.width_mm is not None and args.width_mm <= 0:
        parser.error("--width-mm must be > 0")
    if args.min_font_pt <= 0:
        parser.error("--min-font-pt must be > 0")
    if args.margin_pt < 0:
        parser.error("--margin-pt must be >= 0")

    if args.require_format is not None:
        try:
            args.require_format = parse_required_formats(args.require_format)
        except ValueError as exc:
            parser.error(str(exc))

    report, exit_code = run_checks(args)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    elif exit_code == 2 and "error" in report:
        print(format_human_report(report), file=sys.stderr)
    else:
        print(format_human_report(report))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
