#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Static AST Look-Ahead Bias Guard (`ast_lookahead_guard_cn.py`).

Scans all production strategy engines, paper ledger, and shadow race modules using Python's `ast`
module to block common quantitative look-ahead bugs BEFORE they ever enter production:
  1. Negative `.shift(-k)` (future price/return peeking)
  2. Backward fill `.bfill()` or `.fillna(method='bfill'/'backfill')`
  3. Non-PIT financial date filtering (`report_date` compared against as-of date without `notice_date`/`ann_date`)
  4. `rolling(..., center=True)` centered future-peeking windows

Any legitimate research-only line (e.g. forward return label in IC audit) is kept outside production
strategy engines or explicitly annotated `# lookahead-ok: <reason>`.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_TARGETS = [
    "a_strategy_engine.py",
    "a17_rmt_hrp_engine.py",
    "a18_soft_allweather.py",
    "a19_beat_m2_engine.py",
    "a20_stock_alpha_engine.py",
    "a21_math_trinity_engine.py",
    "a_paper_ledger.py",
    "shadow_race_cn.py",
]


def _const_num(node: ast.AST) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        v = _const_num(node.operand)
        return -v if v is not None else None
    return None


def scan_file_for_lookahead(path: Path) -> List[str]:
    if not path.exists():
        return []
    src = path.read_text(encoding="utf-8", errors="ignore")
    lines = src.splitlines()
    try:
        tree = ast.parse(src, filename=str(path))
    except SyntaxError as e:
        return [f"{path.name}:{e.lineno}: SyntaxError {e.msg}"]

    findings: List[str] = []

    def _exempt(lineno: int) -> bool:
        if 1 <= lineno <= len(lines):
            return "lookahead-ok" in lines[lineno - 1]
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            ln = getattr(node, "lineno", 0)
            if _exempt(ln):
                continue

            # Rule 1: .shift(-k)
            if attr == "shift":
                arg_v = _const_num(node.args[0]) if node.args else None
                for kw in node.keywords:
                    if kw.arg == "periods":
                        arg_v = _const_num(kw.value)
                if arg_v is not None and arg_v < 0:
                    findings.append(f"{path.name}:{ln}: Forbidden negative shift({arg_v:g}) look-ahead")

            # Rule 2: .bfill() / .fillna(method='bfill')
            elif attr == "bfill":
                findings.append(f"{path.name}:{ln}: Forbidden .bfill() backward-fill look-ahead")
            elif attr == "fillna":
                for kw in node.keywords:
                    if kw.arg == "method" and isinstance(kw.value, ast.Constant) and str(kw.value.value).lower() in ("bfill", "backfill"):
                        findings.append(f"{path.name}:{ln}: Forbidden fillna(method='{kw.value.value}') look-ahead")

            # Rule 3: .rolling(..., center=True)
            elif attr == "rolling":
                for kw in node.keywords:
                    if kw.arg == "center" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        findings.append(f"{path.name}:{ln}: Forbidden rolling(center=True) future window")

        # Rule 4: Non-PIT report_date filter without notice_date/ann_date in same file
        if isinstance(node, ast.Compare):
            ln = getattr(node, "lineno", 0)
            if _exempt(ln):
                continue
            seg = lines[ln - 1] if 1 <= ln <= len(lines) else ""
            if ("report_date" in seg) and ("<=" in seg or "<" in seg) and ("notice_date" not in seg) and ("ann_date" not in seg):
                findings.append(f"{path.name}:{ln}: Non-PIT report_date comparison (must gate on notice_date/ann_date)")

    return findings


def run_ast_guard(root: Path = ROOT, targets: List[str] | None = None) -> Tuple[bool, List[str], int]:
    files = [root / f for f in (targets or DEFAULT_TARGETS) if (root / f).exists()]
    all_findings: List[str] = []
    for p in files:
        all_findings.extend(scan_file_for_lookahead(p))
    return (len(all_findings) == 0), all_findings, len(files)


def main() -> int:
    ok, findings, cnt = run_ast_guard()
    if ok:
        print(f"[AST Look-Ahead Guard CN] PASS: {cnt} production files scanned, 0 look-ahead violations.")
        return 0
    print(f"[AST Look-Ahead Guard CN] FAIL: {len(findings)} violation(s) found:")
    for f in findings:
        print("  -", f)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
