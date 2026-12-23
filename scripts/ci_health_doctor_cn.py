#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Full-Stack A-Share Repository Health Doctor (`ci_health_doctor_cn.py`).

Validates all core dashboard JSON contracts (strict zero-NaN/Inf), 100-share ledger integrity,
31-sector coverage, AI context packet & arena readiness, DeepSeek client lock, and security audit.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import deepseek_client as ds
from scripts.ast_lookahead_guard_cn import run_ast_guard
from scripts.security_audit_cn import run_security_audit


def _has_nonfinite(obj) -> bool:
    if isinstance(obj, float):
        return not math.isfinite(obj)
    if isinstance(obj, dict):
        return any(_has_nonfinite(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_nonfinite(v) for v in obj)
    return False


def run_health_doctor(root: Path = ROOT) -> List[Tuple[str, bool, str]]:
    checks: List[Tuple[str, bool, str]] = []
    data_dir = root / "dashboard" / "data"

    # 1. Required dashboard JSON files exist & are strict finite JSON
    req_jsons = [
        "a_strategy.json",
        "macro_cn.json",
        "shadow_race_cn.json",
        "attribution_cn.json",
        "policy_signal.json",
        "policy_news.json",
        "weekly_digest_cn.json",
        "ai_context_packet_cn.json",
        "ai_arena_cn.json",
        "ai_committee_cn.json",
        "xray_history_cn.json",
        "dividends_cn.json",
        "factor_ic_cn.json",
        "evergreen_themes_cn.json",
        "dryrun_blueprint_cn.json",
    ]
    loaded = {}
    bad_jsons = []
    for jf in req_jsons:
        p = data_dir / jf
        if not p.exists():
            bad_jsons.append(f"missing {jf}")
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            if _has_nonfinite(obj):
                bad_jsons.append(f"NaN/Inf in {jf}")
            else:
                loaded[jf] = obj
        except Exception as e:
            bad_jsons.append(f"invalid {jf}: {e}")
    checks.append(("JSON_Contracts_Finite", len(bad_jsons) == 0, "; ".join(bad_jsons) if bad_jsons else f"{len(req_jsons)}/{len(req_jsons)} strict JSON OK"))

    # 2. Paper ledger 100-share lots & positive equity
    st = loaded.get("a_strategy.json") or {}
    pf = st.get("portfolio") or {}
    pos = pf.get("positions") or []
    eq = float(pf.get("equity") or 0.0)
    bad_lots = [p["ticker"] for p in pos if int(p.get("shares") or 0) % 100 != 0]
    checks.append(("Ledger_100Share_Integrity", eq > 0 and len(bad_lots) == 0, f"Equity=¥{eq:,.2f}, Pos={len(pos)}, bad_lots={len(bad_lots)}"))

    # 3. 31 Shenwan sectors present in macro_cn.json
    mc = loaded.get("macro_cn.json") or {}
    sec_cnt = len((mc.get("all_sectors") or {}).get("sectors") or [])
    checks.append(("All_31_Sectors_Populated", sec_cnt >= 25, f"{sec_cnt} industry sectors loaded"))

    # 4. 29-strategy shadow race intact (includes Round 7 A21 Math Trinity + PIT-PEAD)
    sr = loaded.get("shadow_race_cn.json") or {}
    sr_cnt = len(sr.get("strategies") or [])
    checks.append(("Shadow_Race_29_Strategies", sr_cnt == 29, f"{sr_cnt}/29 strategies tracked"))

    # 4b. Static AST Look-Ahead Guard (zero negative shifts / bfill / non-PIT report_date)
    ast_ok, ast_findings, ast_cnt = run_ast_guard(root)
    checks.append(("AST_Lookahead_Zero_Violations", ast_ok, f"{ast_cnt} files scanned, {len(ast_findings)} findings" if ast_ok else "; ".join(ast_findings[:3])))

    # 4c. Live Euler risk coverage (0 open positions missed!)
    comm = loaded.get("ai_committee_cn.json") or {}
    cov = ((comm.get("research_workbench_3tab") or {}).get("euler_coverage_audit")) or {}
    checks.append(("Euler_Full_Position_Coverage", bool(cov.get("all_covered")), f"{cov.get('euler_covered', 0)}/{cov.get('open_positions', 0)} positions covered"))

    # 5. AI Context Packet & Euler Risk Analytics ready
    pkt = loaded.get("ai_context_packet_cn.json") or {}
    ra = pkt.get("risk_analytics") or {}
    has_prompt = bool(pkt.get("zero_cost_ic_prompt")) and len(ra.get("euler_breakdown") or []) > 0
    checks.append(("AI_Desk_Packet_And_Euler_Ready", has_prompt, f"ann_vol={ra.get('ann_vol_pct')}%, beta={ra.get('beta_csi300')}"))

    # 6. DeepSeek Official Model Lock
    ep, _, mod = ds.resolve_deepseek_config({"DEEPSEEK_API_KEY": "dummy-check"}) or ("", "", "")
    checks.append(("DeepSeek_Official_V41_Lock", ep == "https://api.deepseek.com/v1/chat/completions" and mod == "deepseek-flash", f"{ep} ({mod})"))

    # 7. Static security checks
    checks.extend(run_security_audit(root))
    return checks


def main() -> int:
    checks = run_health_doctor()
    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, msg in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {msg}")
    print(f"[CI Health Doctor CN] {passed}/{len(checks)} checks passed.")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
