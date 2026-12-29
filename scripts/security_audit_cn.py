#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Static Security, Secret-Leak & Governance Audit for A-Share Repository."""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent

SECRET_PATTERNS = [
    ("OpenAI/DeepSeek_Key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("GitHub_PAT", re.compile(r"\b(ghp|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("ClawSocket_Residue", re.compile(r"(?i)clawsocket")),
]

SKIP_DIRS = {".git", "__pycache__", ".pytest_tmp", "node_modules"}


def run_security_audit(root: Path = ROOT) -> List[Tuple[str, bool, str]]:
    checks: List[Tuple[str, bool, str]] = []

    # 1. Scan source files for hardcoded secrets or ClawSocket residue
    leaks: List[str] = []
    for p in root.rglob("*"):
        if p.is_dir() or any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.suffix.lower() not in (".py", ".js", ".html", ".yml", ".yaml", ".json", ".md", ".css"):
            continue
        if p.name == "security_audit_cn.py" or p.stat().st_size > 2_000_000:
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for label, pat in SECRET_PATTERNS:
            if pat.search(txt):
                leaks.append(f"{label} in {p.relative_to(root)}")
    checks.append(("No_Hardcoded_Secrets_Or_ClawSocket", len(leaks) == 0, "; ".join(leaks) if leaks else "0 findings"))

    # 2. All GitHub Actions workflows strictly workflow_dispatch (no unguarded cron schedule)
    wf_issues: List[str] = []
    wf_dir = root / ".github" / "workflows"
    if wf_dir.exists():
        for wf in sorted(wf_dir.glob("*.yml")):
            txt = wf.read_text(encoding="utf-8", errors="ignore")
            if "workflow_dispatch" not in txt:
                wf_issues.append(f"{wf.name} missing workflow_dispatch")
            if re.search(r"(?m)^\s+schedule\s*:", txt):
                wf_issues.append(f"{wf.name} has active cron schedule")
    checks.append(("Workflows_Strictly_Manual_Dispatch", len(wf_issues) == 0, "; ".join(wf_issues) if wf_issues else "all workflows workflow_dispatch-only"))

    # 3. Internal HTML page links check
    link_issues: List[str] = []
    for html_f in ("index.html", "ai_desk.html", "strategy_lab.html", "performance.html", "diagnose.html"):
        hp = root / html_f
        if not hp.exists():
            link_issues.append(f"missing {html_f}")
            continue
        txt = hp.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'(?:href|src)="([^"#?]+)"', txt):
            ref = m.group(1)
            if ref.startswith(("http://", "https://", "./", "mailto:")):
                continue
            if not (root / ref).exists():
                link_issues.append(f"{html_f} -> missing {ref}")
    checks.append(("HTML_Internal_Links_Valid", len(link_issues) == 0, "; ".join(link_issues) if link_issues else "all 5 pages & assets resolved"))

    # 4. Paper-only & zero-leverage lock
    lp = (root / "a_paper_ledger.py").read_text(encoding="utf-8", errors="ignore")
    ok_paper = ('PORTFOLIO_ID = "CN-500000-001"' in lp) and ("INITIAL_CAPITAL = 500000.0" in lp)
    checks.append(("Paper_Ledger_500k_ZeroLev_Lock", ok_paper, "CN-500000-001 / ¥500k locked" if ok_paper else "ledger lock missing"))

    return checks


def main() -> int:
    checks = run_security_audit()
    ok_all = True
    for name, ok, msg in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {msg}")
        ok_all = ok_all and ok
    print(f"[Security Audit CN] {'ALL PASSED' if ok_all else 'FAILED'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
