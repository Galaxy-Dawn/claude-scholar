#!/usr/bin/env python3
"""Recompute p-values from reported test statistics and degrees of freedom."""

import argparse
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re
import sys

MAX_ITER = 5000
EPS = 1e-14
FPMIN = 1e-300

SUPERSCRIPT_TRANS = str.maketrans("⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "+-0123456789")

PLAIN_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
SCI_NUM_RE = re.compile(
    r"^(?P<sign>[+-]?)\s*(?P<mant>(?:\d+(?:\.\d+)?|\.\d+))"
    r"(?:"
    r"(?P<exp_e>[eE][+-]?\d+)"
    r"|"
    r"\s*(?P<mul>[×*·x])\s*10\s*"
    r"(?:"
    r"(?P<pow_sym>(?:\^|\*\*)\s*)?(?:\{(?P<exp_b>[+-]?\d+)\}|(?P<exp_u>[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)|(?P<exp_c>[+-]?\d+))"
    r")"
    r")?(?P<stars>\**)$"
)

INLINE_NUM = (
    r"(?P<mant>(?:\d+(?:\.\d+)?|\.\d+))"
    r"(?:"
    r"(?P<exp_e>[eE][+-]?\d+)"
    r"|"
    r"\s*(?:"
    r"(?P<mul_u>[×*·])\s*10\s*(?:(?:\^|\*\*)\s*)?(?:\{(?P<exp_ub>[+-]?\d+)\}|(?P<exp_uu>[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)|(?P<exp_uc>[+-]?\d+))"
    r"|"
    r"(?P<mul_x>x)\s*10\s*(?:\^|\*\*)\s*(?:\{(?P<exp_xb>[+-]?\d+)\}|(?P<exp_xc>[+-]?\d+))"
    r")"
    r")?"
)

STAT_T_RE = re.compile(
    rf"(?<![A-Za-z0-9_])t\s*\(\s*(?P<df>{PLAIN_NUM})\s*\)\s*[:=]\s*(?P<val>[-+]?\s*{INLINE_NUM})(?![A-Za-z0-9_])(?!\.\d)",
    re.IGNORECASE,
)
STAT_F_RE = re.compile(
    rf"(?<![A-Za-z0-9_])f\s*\(\s*(?P<df1>{PLAIN_NUM})\s*,\s*(?P<df2>{PLAIN_NUM})\s*\)\s*[:=]\s*(?P<val>\+?\s*{INLINE_NUM})(?![A-Za-z0-9_])(?!\.\d)",
    re.IGNORECASE,
)
STAT_CHI2_RE = re.compile(
    rf"(?<![A-Za-z0-9_])(?:chi|χ|x)\s*(?:²|\^?2)\s*\(\s*(?P<df>{PLAIN_NUM})\s*\)\s*[:=]\s*(?P<val>\+?\s*{INLINE_NUM})(?![A-Za-z0-9_])(?!\.\d)",
    re.IGNORECASE,
)
STAT_R_RE = re.compile(
    rf"(?<![A-Za-z0-9_])r\s*\(\s*(?P<df>{PLAIN_NUM})\s*\)\s*[:=]\s*(?P<val>[-+]?\s*{INLINE_NUM})(?![A-Za-z0-9_])(?!\.\d)",
    re.IGNORECASE,
)
STAT_Z_RE = re.compile(
    rf"(?<![A-Za-z0-9_])z\s*[:=]\s*(?P<val>[-+]?\s*{INLINE_NUM})(?![A-Za-z0-9_])(?!\.\d)",
    re.IGNORECASE,
)
P_INLINE_RE = re.compile(
    rf"(?<![A-Za-z0-9_])p(?:[\s-]?values?)?\s*(?:"
    rf"[:]\s*(?P<op_c><=|>=|≤|≥|<|>)"
    rf"|(?P<op><=|>=|≤|≥|=|<|>)"
    rf"|[:]"
    rf")\s*(?P<val>\+?\s*{INLINE_NUM})(?![A-Za-z0-9_])(?!\.\d)",
    re.IGNORECASE,
)

P_BARE_RE = re.compile(r"^\s*(?P<op><=|>=|≤|≥|=|<|>)?\s*(?P<val>.+?)\s*$")
TABLE_SEP_CELL_RE = re.compile(r"^\s*:?-+:?\s*$")
HEADER_DF_RE = [
    (re.compile(r"^t\s*\(\s*([^)]+)\s*\)$", re.IGNORECASE), "t"),
    (re.compile(r"^f\s*\(\s*([^,)]+)\s*,\s*([^)]+)\s*\)$", re.IGNORECASE), "F"),
    (re.compile(r"^(?:chi|χ|x)\s*(?:²|\^?2)\s*\(\s*([^)]+)\s*\)$", re.IGNORECASE), "chi2"),
    (re.compile(r"^r\s*\(\s*([^)]+)\s*\)$", re.IGNORECASE), "r"),
]
BARE_STAT_HEADERS = {
    "z": ("bare", "z"),
    "z-score": ("bare", "z"), "z score": ("bare", "z"),
    "z-statistic": ("bare", "z"), "z statistic": ("bare", "z"),
    "z-value": ("bare", "z"), "z value": ("bare", "z"),
    "t": ("bare_needs_df", "t"),
    "t-statistic": ("bare_needs_df", "t"), "t statistic": ("bare_needs_df", "t"),
    "t-value": ("bare_needs_df", "t"), "t value": ("bare_needs_df", "t"),
    "f": ("bare_needs_df", "F"),
    "f-statistic": ("bare_needs_df", "F"), "f statistic": ("bare_needs_df", "F"),
    "f-value": ("bare_needs_df", "F"), "f value": ("bare_needs_df", "F"),
    "χ²": ("bare_needs_df", "chi2"), "χ2": ("bare_needs_df", "chi2"),
    "chi2": ("bare_needs_df", "chi2"), "chi^2": ("bare_needs_df", "chi2"),
    "chi-square": ("bare_needs_df", "chi2"), "chi-squared": ("bare_needs_df", "chi2"),
    "x2": ("bare_needs_df", "chi2"),
    "r": ("bare_needs_df", "r"),
    "r-value": ("bare_needs_df", "r"), "r value": ("bare_needs_df", "r"),
    "pearson r": ("bare_needs_df", "r"),
}


def _betacf(a, b, x):
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) >= FPMIN else FPMIN)
    h = d
    for m in range(1, MAX_ITER + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) >= FPMIN else FPMIN)
        c = 1.0 + aa / c
        c = c if abs(c) >= FPMIN else FPMIN
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) >= FPMIN else FPMIN)
        c = 1.0 + aa / c
        c = c if abs(c) >= FPMIN else FPMIN
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= EPS:
            break
    return h


def reg_incomplete_beta(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_bt = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log(1.0 - x)
    )
    bt = 0.0 if log_bt < -745.0 else math.exp(log_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        val = bt * _betacf(a, b, x) / a
    else:
        val = 1.0 - bt * _betacf(b, a, 1.0 - x) / b
    return max(0.0, min(1.0, val))


def reg_incomplete_gamma_upper(a, x):
    if x <= 0.0:
        return 1.0
    gln = math.lgamma(a)
    log_prefix = -x + a * math.log(x) - gln
    prefix = 0.0 if log_prefix < -745.0 else math.exp(log_prefix)
    if x < a + 1.0:
        ap = a
        term = 1.0 / a
        total = term
        for _ in range(MAX_ITER):
            ap += 1.0
            term *= x / ap
            total += term
            if abs(term) <= abs(total) * EPS:
                break
        return max(0.0, min(1.0, 1.0 - total * prefix))
    b = x + 1.0 - a
    c = 1.0 / FPMIN
    d = 1.0 / (b if abs(b) >= FPMIN else FPMIN)
    h = d
    for i in range(1, MAX_ITER + 1):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        d = 1.0 / (d if abs(d) >= FPMIN else FPMIN)
        c = b + an / c
        c = c if abs(c) >= FPMIN else FPMIN
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= EPS:
            break
    return max(0.0, min(1.0, prefix * h))


def compute_p(test, stat, df, one_tailed=False):
    if test == "t":
        t2 = stat * stat
        p = 0.0 if not math.isfinite(t2) else reg_incomplete_beta(df[0] / 2.0, 0.5, df[0] / (df[0] + t2))
        return p / 2.0 if one_tailed else p
    if test == "F":
        prod = df[0] * stat
        return 0.0 if not math.isfinite(prod) else reg_incomplete_beta(df[1] / 2.0, df[0] / 2.0, df[1] / (df[1] + prod))
    if test == "chi2":
        x = stat / 2.0
        return 0.0 if not math.isfinite(x) else reg_incomplete_gamma_upper(df[0] / 2.0, x)
    if test == "r":
        r2 = stat * stat
        if r2 >= 1.0:
            return 0.0
        t_val = stat * math.sqrt(df[0] / (1.0 - r2))
        return compute_p("t", t_val, df, one_tailed=one_tailed)
    if test == "z":
        p = math.erfc(abs(stat) / math.sqrt(2.0))
        return p / 2.0 if one_tailed else p
    raise ValueError(f"Unsupported test: {test}")


def stat_abs_interval(test, dec_x, half_ulp):
    lo_f = float(dec_x - half_ulp)
    hi_f = float(dec_x + half_ulp)
    if test in ("F", "chi2"):
        return max(0.0, lo_f), hi_f
    if test == "r":
        lo_f = max(-1.0, min(1.0, lo_f))
        hi_f = max(-1.0, min(1.0, hi_f))
    abs_lo = 0.0 if lo_f <= 0.0 <= hi_f else min(abs(lo_f), abs(hi_f))
    abs_hi = max(abs(lo_f), abs(hi_f))
    return abs_lo, abs_hi


def parse_decimal_with_precision(raw_text):
    text = raw_text.strip().replace("−", "-")
    match = SCI_NUM_RE.match(text)
    if not match:
        return None
    sign = -1 if match.group("sign") == "-" else 1
    mant_str = match.group("mant")
    try:
        mant = Decimal(mant_str)
    except (InvalidOperation, ArithmeticError):
        return None
    mant_exp = mant.as_tuple().exponent
    if not isinstance(mant_exp, int):
        return None
    total_exp = mant_exp
    scale_exp = 0
    if match.group("exp_e") is not None:
        e_exp = int(match.group("exp_e")[1:])
        total_exp += e_exp
        mant = Decimal(mant_str + match.group("exp_e"))
    elif match.group("mul") is not None:
        exp_raw = match.group("exp_b") or match.group("exp_u") or match.group("exp_c")
        if exp_raw is None:
            return None
        if match.group("exp_u") is not None:
            exp_raw = exp_raw.translate(SUPERSCRIPT_TRANS)
        scale_exp = int(exp_raw)
        total_exp += scale_exp
    try:
        val = Decimal(sign) * (mant * Decimal(f"1e{scale_exp}") if scale_exp else mant)
        half_ulp = Decimal("0.5") * Decimal(f"1e{total_exp}")
    except (InvalidOperation, ArithmeticError):
        return None
    return float(val), val, half_ulp


def normalize_text(text):
    text = text.replace("−", "-")
    text = re.sub(r"\\chi\s*(?:\^\s*\{?2\}?|²|2)", "χ2", text, flags=re.IGNORECASE)
    text = re.sub(r"\\times", "×", text, flags=re.IGNORECASE)
    text = text.replace("`", " ")
    text = re.sub(r"\*\*([^*]+)\*\*", r" \1 ", text)
    text = re.sub(r"__([^_]+)__", r" \1 ", text)
    text = re.sub(r"(?<!\w)\*([^*\s]+)\*(?!\w)", r" \1 ", text)
    text = re.sub(r"(?<!\w)_([^_\s]+)_(?!\w)", r" \1 ", text)
    return text.replace("$", " ")


def normalize_header(cell):
    return re.sub(r"\s+", " ", normalize_text(cell).strip()).lower()


def normalize_p_op(op_raw):
    if op_raw in (None, "=", ":"):
        return "="
    return {"≤": "<=", "≥": ">="}.get(op_raw, op_raw)


def split_table_row(line):
    stripped = line.strip()
    if "|" not in stripped:
        return None
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]
    return [cell.replace("\\|", "|").strip() for cell in re.split(r"(?<!\\)\|", stripped)]


def classify_headers(cells):
    p_cols, stat_cols = [], []
    df_col = df1_col = df2_col = None
    for idx, cell in enumerate(cells):
        h = normalize_header(cell)
        if h in ("p", "p-value", "p value"):
            p_cols.append(idx)
        elif h in ("df", "d.f.", "dof", "degrees of freedom"):
            df_col = idx
        elif h in ("df1", "df_num", "num df", "numerator df"):
            df1_col = idx
        elif h in ("df2", "df_den", "den df", "denominator df"):
            df2_col = idx
        elif h in ("statistic", "test statistic", "stat", "statistics"):
            stat_cols.append((idx, "inline", None, None))
        elif h in BARE_STAT_HEADERS:
            mode, test = BARE_STAT_HEADERS[h]
            stat_cols.append((idx, mode, test, None))
        else:
            for pattern, test in HEADER_DF_RE:
                if m := pattern.match(h):
                    parts = [parse_decimal_with_precision(p) for p in m.group(1).split(",")]
                    df_vals = [p[0] for p in parts] if all(parts) else None
                    stat_cols.append((idx, "bare", test, df_vals))
                    break

    has_p_or_df = bool(p_cols) or df_col is not None or df1_col is not None or df2_col is not None
    stat_cols = [col for col in stat_cols if col[1] != "bare_needs_df" or has_p_or_df]
    return {
        "p_cols": p_cols,
        "df_col": df_col,
        "df1_col": df1_col,
        "df2_col": df2_col,
        "stat_cols": stat_cols,
    }


def extract_inline_stats(norm_text):
    found = []
    specs = (
        ("t", STAT_T_RE, True),
        ("F", STAT_F_RE, False),
        ("chi2", STAT_CHI2_RE, False),
        ("r", STAT_R_RE, True),
        ("z", STAT_Z_RE, True),
    )
    for test, pattern, signed in specs:
        for m in pattern.finditer(norm_text):
            parsed = parse_decimal_with_precision(m.group("val"))
            if parsed is None:
                continue
            stat_val, dec_val, half_ulp = parsed
            if not math.isfinite(stat_val):
                continue
            if (test == "r" and abs(stat_val) > 1.0) or (not signed and stat_val < 0.0):
                continue
            if test == "z":
                df, df_valid = None, True
            elif test == "F":
                p1 = parse_decimal_with_precision(m.group("df1"))
                p2 = parse_decimal_with_precision(m.group("df2"))
                df = [p1[0], p2[0]] if p1 and p2 else None
                df_valid = df is not None and df[0] > 0.0 and df[1] > 0.0
            else:
                p_df = parse_decimal_with_precision(m.group("df"))
                df = [p_df[0]] if p_df else None
                df_valid = df is not None and df[0] > 0.0
            found.append({
                "pos": m.start(), "text": m.group(0).strip(), "test": test,
                "df": df, "df_valid": df_valid, "stat": stat_val, "dec": dec_val, "half_ulp": half_ulp,
            })
    found.sort(key=lambda item: item["pos"])
    return found


def extract_inline_ps(norm_text):
    found = []
    for m in P_INLINE_RE.finditer(norm_text):
        parsed = parse_decimal_with_precision(m.group("val"))
        if parsed is None:
            continue
        p_val, dec_val, half_ulp = parsed
        if not math.isfinite(p_val) or p_val < 0.0 or p_val > 1.0:
            continue
        op = normalize_p_op(m.group("op_c") or m.group("op"))
        found.append({
            "pos": m.start(), "text": m.group(0).strip(), "op": op,
            "p": p_val, "dec": dec_val, "half_ulp": half_ulp,
        })
    found.sort(key=lambda item: item["pos"])
    return found


def extract_row_df(cells, table_info):
    df_col, df1_col, df2_col = table_info["df_col"], table_info["df1_col"], table_info["df2_col"]
    if df1_col is not None and df2_col is not None and max(df1_col, df2_col) < len(cells):
        p1 = parse_decimal_with_precision(cells[df1_col])
        p2 = parse_decimal_with_precision(cells[df2_col])
        if p1 and p2:
            return [p1[0], p2[0]]
    if df_col is not None and df_col < len(cells):
        raw = cells[df_col].strip().strip("()[]")
        parts = [parse_decimal_with_precision(p) for p in raw.split(",") if p.strip()]
        if parts and all(parts):
            return [p[0] for p in parts]
    return None


def parse_bare_stat_cell(raw_cell, pos, test, df):
    cleaned = normalize_text(raw_cell).strip()
    if not cleaned:
        return None
    inline = extract_inline_stats(cleaned)
    if inline:
        item = inline[0]
        item["pos"] = pos
        return item
    parsed = parse_decimal_with_precision(cleaned)
    if parsed is None:
        return None
    stat_val, dec_val, half_ulp = parsed
    if not math.isfinite(stat_val):
        return None
    if (test == "r" and abs(stat_val) > 1.0) or (test in ("F", "chi2") and stat_val < 0.0):
        return None
    return {
        "pos": pos, "text": raw_cell.strip(), "test": test,
        "df": df, "df_valid": None, "stat": stat_val, "dec": dec_val, "half_ulp": half_ulp,
    }


def parse_bare_p_cell(raw_cell, pos):
    cleaned = normalize_text(raw_cell).strip()
    if not cleaned:
        return None
    m = P_BARE_RE.match(cleaned)
    if not m:
        return None
    op = normalize_p_op(m.group("op"))
    parsed = parse_decimal_with_precision(m.group("val"))
    if parsed is None:
        return None
    p_val, dec_val, half_ulp = parsed
    if not math.isfinite(p_val) or p_val < 0.0 or p_val > 1.0:
        return None
    return {
        "pos": pos, "text": f"p {op} {m.group('val').strip()}", "op": op,
        "p": p_val, "dec": dec_val, "half_ulp": half_ulp,
    }


def pair_items(stats, ps):
    pairs = []
    used_p = set()
    stat_p = [None] * len(stats)
    for i, s in enumerate(stats):
        next_pos = stats[i + 1]["pos"] if i + 1 < len(stats) else (float("inf"), float("inf"))
        for j, p in enumerate(ps):
            if j not in used_p and s["pos"] <= p["pos"] < next_pos:
                stat_p[i] = j
                used_p.add(j)
                break
    for i, s in enumerate(stats):
        if stat_p[i] is not None:
            continue
        prev_pos = stats[i - 1]["pos"] if i > 0 else (-1, -1)
        for j, p in enumerate(ps):
            if j not in used_p and prev_pos < p["pos"] <= s["pos"]:
                stat_p[i] = j
                used_p.add(j)
    for i, s in enumerate(stats):
        pairs.append((s, ps[stat_p[i]] if stat_p[i] is not None else None))
    unmatched_ps = [p for j, p in enumerate(ps) if j not in used_p]
    return pairs, unmatched_ps


def make_entry(line_no, text, test, df, stat, p_item, recomputed, p_range, status, reason=None):
    entry = {
        "line": line_no,
        "text": text,
        "test": test,
        "df": df,
        "statistic": stat,
        "reported_p": p_item["p"] if p_item else None,
        "reported_op": p_item["op"] if p_item else None,
        "recomputed_p": recomputed,
        "recomputed_p_range": p_range,
        "status": status,
    }
    if reason is not None:
        entry["reason"] = reason
    return entry


def evaluate_entry(line_no, stat, p_item, alpha, one_tailed):
    if stat is None:
        return make_entry(
            line_no, p_item["text"], None, None, None, p_item,
            None, None, "not_checked", reason="missing_statistic",
        )

    df, test = stat["df"], stat["test"]
    if stat["df_valid"] is None:
        if test == "z":
            df_valid = True
        elif test == "F":
            df_valid = df is not None and len(df) == 2 and df[0] > 0.0 and df[1] > 0.0
        else:
            df_valid = df is not None and len(df) == 1 and df[0] > 0.0
    else:
        df_valid = stat["df_valid"]

    if not df_valid:
        reason = "missing_df" if df is None else "invalid_df"
        return make_entry(
            line_no, stat["text"], test, df, stat["stat"], p_item,
            None, None, "not_checked", reason=reason,
        )

    abs_lo, abs_hi = stat_abs_interval(test, stat["dec"], stat["half_ulp"])
    p_point = compute_p(test, stat["stat"], df, one_tailed=one_tailed)
    p_a = compute_p(test, abs_lo, df, one_tailed=one_tailed)
    p_b = compute_p(test, abs_hi, df, one_tailed=one_tailed)
    p_min, p_max = (p_a, p_b) if p_a <= p_b else (p_b, p_a)

    if p_item is None:
        return make_entry(
            line_no, stat["text"], test, df, stat["stat"], None,
            p_point, [p_min, p_max], "not_checked", reason="missing_p",
        )

    op = p_item["op"]
    v_dec = p_item["dec"]
    rep_lo_dec = max(Decimal(0), v_dec - p_item["half_ulp"])
    rep_hi_dec = min(Decimal(1), v_dec + p_item["half_ulp"])
    p_min_dec = Decimal.from_float(p_min)
    p_max_dec = Decimal.from_float(p_max)
    alpha_dec = Decimal(str(alpha))

    if op == "=":
        is_consistent = rep_lo_dec <= p_max_dec and rep_hi_dec >= p_min_dec
    elif op == "<":
        is_consistent = p_min_dec < v_dec
    elif op == "<=":
        is_consistent = p_min_dec <= v_dec
    elif op == ">":
        is_consistent = p_max_dec > v_dec
    else:
        is_consistent = p_max_dec >= v_dec

    if is_consistent:
        status = "consistent"
    else:
        comp_sig = p_max_dec < alpha_dec
        comp_nonsig = p_min_dec >= alpha_dec
        if op == "=":
            rep_sig, rep_nonsig = rep_hi_dec < alpha_dec, rep_lo_dec >= alpha_dec
        elif op == "<":
            rep_sig, rep_nonsig = v_dec <= alpha_dec, False
        elif op == "<=":
            rep_sig, rep_nonsig = v_dec < alpha_dec, False
        else:
            rep_sig, rep_nonsig = False, v_dec >= alpha_dec
        status = "decision_changed" if ((rep_sig and comp_nonsig) or (rep_nonsig and comp_sig)) else "inconsistent"

    return make_entry(
        line_no, f"{stat['text']}, {p_item['text']}", test, df, stat["stat"], p_item,
        p_point, [p_min, p_max], status,
    )


def append_line_results(results, line_no, stats, ps, alpha, one_tailed):
    if not stats and not ps:
        return
    pairs, unmatched_ps = pair_items(stats, ps)
    for s_item, p_item in pairs:
        results.append(evaluate_entry(line_no, s_item, p_item, alpha, one_tailed))
    for p_item in unmatched_ps:
        results.append(evaluate_entry(line_no, None, p_item, alpha, one_tailed))


def check_text(text, alpha=0.05, one_tailed=False):
    lines = text.lstrip("\ufeff").splitlines()
    results = []
    in_fence = False
    fence_char = None
    table_info = None
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        stripped = raw_line.strip()

        if stripped.startswith("```") or stripped.startswith("~~~"):
            marker = stripped[:3]
            if not in_fence:
                in_fence, fence_char, table_info = True, marker, None
            elif marker == fence_char:
                in_fence, fence_char = False, None
            i += 1
            continue
        if in_fence:
            i += 1
            continue

        if i + 1 < len(lines) and "|" in raw_line:
            header_cells = split_table_row(raw_line)
            sep_cells = split_table_row(lines[i + 1])
            if header_cells and sep_cells and len(sep_cells) >= 2 and all(TABLE_SEP_CELL_RE.match(c) for c in sep_cells):
                table_info = classify_headers(header_cells)
                i += 2
                continue

        if table_info is not None:
            if not stripped or "|" not in raw_line or stripped.startswith("#"):
                table_info = None
            else:
                cells = split_table_row(raw_line)
                if cells is None:
                    table_info = None
                else:
                    stats, ps = [], []
                    inline_stat_cols, inline_p_cols = set(), set()
                    row_df = extract_row_df(cells, table_info)
                    for col_idx, cell in enumerate(cells):
                        norm = normalize_text(cell)
                        c_stats = extract_inline_stats(norm)
                        for item in c_stats:
                            item["pos"] = (col_idx, item["pos"])
                        if c_stats:
                            inline_stat_cols.add(col_idx)
                            stats.extend(c_stats)
                        c_ps = extract_inline_ps(norm)
                        for item in c_ps:
                            item["pos"] = (col_idx, item["pos"])
                        if c_ps:
                            inline_p_cols.add(col_idx)
                            ps.extend(c_ps)
                    for col_idx, mode, test, header_df in table_info["stat_cols"]:
                        if mode == "inline" or col_idx in inline_stat_cols or col_idx >= len(cells):
                            continue
                        item = parse_bare_stat_cell(cells[col_idx], (col_idx, 0), test, header_df)
                        if item is not None:
                            if mode == "bare_needs_df":
                                item["df"] = row_df
                            stats.append(item)
                    for col_idx in table_info["p_cols"]:
                        if col_idx in inline_p_cols or col_idx >= len(cells):
                            continue
                        p_item = parse_bare_p_cell(cells[col_idx], (col_idx, 0))
                        if p_item is not None:
                            ps.append(p_item)
                    stats.sort(key=lambda item: item["pos"])
                    ps.sort(key=lambda item: item["pos"])
                    append_line_results(results, i + 1, stats, ps, alpha, one_tailed)
                    i += 1
                    continue

        norm = normalize_text(raw_line)
        inline_stats = extract_inline_stats(norm)
        inline_ps = extract_inline_ps(norm)
        for item in inline_stats:
            item["pos"] = (0, item["pos"])
        for item in inline_ps:
            item["pos"] = (0, item["pos"])
        append_line_results(results, i + 1, inline_stats, inline_ps, alpha, one_tailed)
        i += 1

    counts = {
        "total": len(results), "checked": 0, "consistent": 0,
        "inconsistent": 0, "decision_changed": 0, "not_checked": 0,
    }
    for item in results:
        counts[item["status"]] += 1
        if item["status"] != "not_checked":
            counts["checked"] += 1
    overall = "inconsistent" if (counts["inconsistent"] or counts["decision_changed"]) else "consistent"
    return {"status": overall, "results": results, "counts": counts, "assumptions_checked": False}


def format_text_report(payload):
    lines = []
    for item in payload["results"]:
        rng = item.get("recomputed_p_range")
        range_str = f"recomputed p in [{rng[0]:.5g}, {rng[1]:.5g}]" if rng is not None else "recomputed p n/a"
        status_part = f"{item['status']} ({item['reason']})" if item.get("reason") else item["status"]
        lines.append(f"line {item['line']}: {item['text']} -> {range_str} -> {status_part}")
    c = payload["counts"]
    lines.append(
        f"summary: checked={c['checked']} consistent={c['consistent']} "
        f"inconsistent={c['inconsistent']} decision_changed={c['decision_changed']} "
        f"not_checked={c['not_checked']}"
    )
    return "\n".join(lines) + "\n"


def check_file(path, alpha=0.05, one_tailed=False):
    if path.is_dir():
        raise ValueError(f"Expected a file, got directory: {path}")
    return check_text(path.read_text(encoding="utf-8"), alpha=alpha, one_tailed=one_tailed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check_cmd = sub.add_parser("check", help="Check reported p-values in a text or Markdown file")
    check_cmd.add_argument("file", type=Path, help="Path to the file to check")
    check_cmd.add_argument("--alpha", type=float, default=0.05, help="Significance threshold (default: 0.05)")
    check_cmd.add_argument(
        "--one-tailed",
        action="store_true",
        help="Use one-tailed p-values for t, z, and r statistics (F and chi2 unchanged)",
    )
    check_cmd.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    def fail(message):
        if args.json:
            counts = {
                "total": 0, "checked": 0, "consistent": 0,
                "inconsistent": 0, "decision_changed": 0, "not_checked": 0,
            }
            print(json.dumps({
                "status": "error", "error": message, "results": [],
                "counts": counts, "assumptions_checked": False,
            }, indent=2))
        else:
            print(f"error: {message}", file=sys.stderr)
        return 2

    if not (math.isfinite(args.alpha) and 0.0 < args.alpha < 1.0):
        return fail(f"--alpha must be strictly between 0 and 1, got {args.alpha}")
    try:
        payload = check_file(args.file, alpha=args.alpha, one_tailed=args.one_tailed)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return fail(str(error))

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        sys.stdout.write(format_text_report(payload))
    return 1 if payload["status"] == "inconsistent" else 0


if __name__ == "__main__":
    sys.exit(main())
