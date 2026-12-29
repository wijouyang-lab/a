#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-Command A-Share Operations Control Panel (`ops_master_cn.py`).

Usage:
  python scripts/ops_master_cn.py --status   # Live snapshot: ledger, Euler risk, 31 sectors, QDII, halt & health
  python scripts/ops_master_cn.py --doctor   # Run full 10-check health doctor + 10-scenario chaos drill
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai_pm_cn.prompt_eval_bench_cn import run_prompt_eval_bench_cn
from ai_pm_cn.stress_exam_cn import run_stress_exam_cn
from scripts.chaos_drill_cn import run_all_drills
from scripts.ci_health_doctor_cn import run_health_doctor
from scripts.emergency_halt_cn import read_state


def _load(name: str) -> dict:
    p = ROOT / "dashboard" / "data" / name
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def print_status() -> int:
    strat = _load("a_strategy.json")
    macro = _load("macro_cn.json")
    pkt = _load("ai_context_packet_cn.json")
    arena = _load("ai_arena_cn.json")
    halt = read_state()

    pf = strat.get("portfolio") or {}
    st = strat.get("strategy") or {}
    ra = pkt.get("risk_analytics") or {}
    mv = pkt.get("macro_and_valuation") or {}
    qd = mv.get("quadrant") or {}
    sec = macro.get("all_sectors") or {}

    print("=" * 68)
    print("  🇨🇳 Invest Terminal CN · A股实盘模拟运维总控台 (ops_master_cn)")
    print("=" * 68)
    h_flag = "🛑 HALTED (" + str(halt.get("reason") or "") + ")" if (halt.get("ai_halted") or halt.get("all_halted")) else "🟢 NORMAL"
    print(f"  主策略     : {st.get('id')} | 状态: {strat.get('regime')} | 急停状态: {h_flag}")
    print(f"  模拟盘净值 : ¥{float(pf.get('equity') or 0):,.2f} ({float(pf.get('return_pct') or 0):+.2f}%) | 现金: ¥{float(pf.get('cash') or 0):,.2f} | 持仓: {len(pf.get('positions') or [])} 只")
    print(f"  欧拉风控   : 60D年化波动 {ra.get('ann_vol_pct')}% | 95% 1日VaR {ra.get('var_95_1d_pct')}% (¥{ra.get('var_95_1d_cny')}) | β(300)={ra.get('beta_csi300')} | 容量≈¥{ra.get('est_capacity_wan')}万")
    print(f"  宏观估值   : {qd.get('quadrant')} | 沪深300 ERP +{mv.get('csi300_erp_pct')}% | 两融 ¥{mv.get('margin_trillion_cny')}万亿")
    top3 = ", ".join(f"{x['name']}({x['chg_1d']:+.2f}%)" for x in (sec.get("top_1d") or [])[:3])
    bot3 = ", ".join(f"{x['name']}({x['chg_1d']:+.2f}%)" for x in (sec.get("bottom_1d") or [])[:3])
    print(f"  申万31行业 : {sec.get('up_sectors',0)}涨/{sec.get('down_sectors',0)}跌 | 领涨: {top3} | 领跌: {bot3}")
    bub = ", ".join(f"{x['ticker']}(+{x['premium_pct']}%)" for x in (pkt.get("qdii_bubble_alerts") or [])[:4]) or "无"
    print(f"  QDII溢价警报: {bub}")
    ann = _load("cn_announcement_radar.json")
    cal = _load("ai_calibration_cn.json")
    apr = _load("ai_approval_queue_cn.json")
    pend = sum(1 for x in (apr.get("items") or []) if x.get("status") == "PENDING")
    print(f"  巨潮公告雷达: 已扫 {ann.get('stocks_scanned', 0)} 只 | 持仓雷区告警 {ann.get('holding_risk_alerts_count', 0)} 条 | 全池告警 {ann.get('total_risk_alerts_count', 0)} 条")
    print(f"  AI治理与校准: 赛马 {len(arena.get('leaderboard') or [])} 位 | 校准 {cal.get('status', 'WARMING_UP')} (门槛 {cal.get('recommended_min_confidence', 0.6)}) | 待审批 {pend} 笔")
    checks = run_health_doctor(ROOT)
    ok_cnt = sum(1 for _, ok, _ in checks if ok)
    print(f"  全仓体检   : {ok_cnt}/{len(checks)} PASS")
    print("=" * 68)
    return 0 if ok_cnt == len(checks) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="A-Share Master Operations CLI")
    ap.add_argument("--status", action="store_true", help="Print live ops status summary")
    ap.add_argument("--doctor", action="store_true", help="Run full health doctor + 10-scenario chaos drill")
    args = ap.parse_args()

    if args.doctor:
        hc = run_health_doctor(ROOT)
        cd = run_all_drills()
        ex_res, ex_ok, ex_tot = run_stress_exam_cn(write_json=False)
        fz_res, fz_ok, fz_tot = run_prompt_eval_bench_cn(write_json=False)
        h_ok = sum(1 for _, ok, _ in hc if ok)
        c_ok = sum(1 for _, ok, _ in cd if ok)
        print(f"[Doctor] Health={h_ok}/{len(hc)}, Chaos={c_ok}/{len(cd)}, StressExam={ex_ok}/{ex_tot}, FuzzBench={fz_ok}/{fz_tot}")
        for name, ok, msg in hc + cd:
            if not ok:
                print(f"  [FAIL] {name}: {msg}")
        for r in ex_res + fz_res:
            if not r["passed"]:
                print(f"  [FAIL] {r['id']}: {r['detail']}")
        return 0 if (h_ok == len(hc) and c_ok == len(cd) and ex_ok == ex_tot and fz_ok == fz_tot) else 1

    return print_status()


if __name__ == "__main__":
    raise SystemExit(main())
