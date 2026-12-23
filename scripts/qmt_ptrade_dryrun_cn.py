#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Strictly Read-Only A-Share QMT/PTrade Dry-Run Execution Blueprint & Smart Limit Chasing State Machine.

NEVER connects to or places orders on any real broker!
Validates every queued/simulated order against live China A-share microstructure rules:
  1. 100-Share Integer Lot Rounding (1手 = 100股; sells allow odd-lot full liquidation)
  2. T+1 Sell-Lock Verification (blocks same-day sell of shares bought today)
  3. ±10% / ±20% Limit-Up / Limit-Down Collar Calculation
  4. Smart Limit-Order Chasing State Machine (for future QMT/PTrade execution):
       S0_INIT_LIMIT -> S1_WAIT_15S -> S2_STEP_2TICKS -> S3_SLIPPAGE_CAP_15BPS -> S4_HALT_AT_LIMIT / REQUEUE
  5. Exports `dashboard/data/dryrun_blueprint_cn.json` consumed by `ai_desk.html`.
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_paper_ledger as ledger
import a_universe as au

OUT_FILE = ROOT / "dashboard" / "data" / "dryrun_blueprint_cn.json"
BJ_TZ = timezone(timedelta(hours=8))

CHASING_STATE_MACHINE = [
    {"state": "S0_INIT_LIMIT", "rule": "按买一/卖一 ±0.05% 下达初始限价单（严禁市价扫单）", "timeout_s": 15},
    {"state": "S1_WAIT_15S", "rule": "等待 15 秒成交回报；全部成交 -> DONE", "timeout_s": 15},
    {"state": "S2_STEP_2TICKS", "rule": "未成交则撤单并按 2 个最小价位（¥0.02 / ETF ¥0.002）微步追单，最多 3 轮", "timeout_s": 45},
    {"state": "S3_SLIPPAGE_CAP", "rule": "累计追价严格锁死在基准价 ±15 bps 以内，超限立即停止追价", "timeout_s": 0},
    {"state": "S4_LIMIT_COLLAR_GUARD", "rule": "触及涨跌停板(±10%/±20%)或停牌 -> 挂起并顺延至次日开盘(T+1)", "timeout_s": 0},
]


def _tick_size(tk: str) -> float:
    return 0.001 if au.is_etf(tk) else 0.01


def _round_tick(px: float, tick: float) -> float:
    if tick <= 0:
        return round(px, 3)
    return round(round(px / tick) * tick, 3 if tick < 0.01 else 2)


def simulate_order_blueprint(
    ticker: str,
    name: str,
    side: str,
    shares: int,
    ref_px: float,
    entry_date: Optional[str],
    exec_date: str,
    reason: str = "",
) -> Dict[str, Any]:
    tk = str(ticker).upper().strip()
    sd = str(side).upper().strip()
    is_etf = au.is_etf(tk)
    tick = _tick_size(tk)
    lim_pct = au.get_limit_pct(tk)
    lim_up = _round_tick(ref_px * (1.0 + lim_pct), tick)
    lim_dn = _round_tick(ref_px * (1.0 - lim_pct), tick)

    # 100-share integer lot validation
    lot_ok = (shares > 0 and shares % 100 == 0)
    adj_shares = int(shares // 100) * 100 if sd == "BUY" else int(shares)

    # T+1 Sell-Lock guard (non-T+0 ETFs & all A-share stocks cannot sell shares bought same day)
    t0_etfs = {"511880.SH", "511990.SH", "511090.SH", "511260.SH", "511010.SH", "518880.SH", "513100.SH", "513500.SH"}
    t1_locked = (sd == "SELL") and (tk not in t0_etfs) and bool(entry_date) and (str(entry_date)[:10] == str(exec_date)[:10])

    # Smart limit chasing collar (max ±15 bps)
    init_limit = _round_tick(ref_px * (1.0005 if sd == "BUY" else 0.9995), tick)
    max_chase = _round_tick(
        min(lim_up, ref_px * 1.0015) if sd == "BUY" else max(lim_dn, ref_px * 0.9985),
        tick,
    )
    est_gross = round(adj_shares * ref_px, 2)
    est_fee = round(ledger.calc_fee(tk, sd, est_gross), 2) if est_gross > 0 else 0.0

    blocks: List[str] = []
    if adj_shares <= 0:
        blocks.append("不足1手(100股)")
    if t1_locked:
        blocks.append("T+1当日买入锁定禁卖")
    if ref_px <= 0:
        blocks.append("缺少参考价")

    return {
        "ticker": tk,
        "name": name,
        "side": sd,
        "is_etf": is_etf,
        "shares": adj_shares,
        "lot_valid": lot_ok,
        "t1_locked": t1_locked,
        "ref_price": round(ref_px, 3),
        "init_limit_price": init_limit,
        "max_chase_price": max_chase,
        "limit_up": lim_up,
        "limit_down": lim_dn,
        "limit_band_pct": int(lim_pct * 100),
        "est_gross_cny": est_gross,
        "est_fee_cny": est_fee,
        "status": "BLOCKED" if blocks else "READY_DRY_RUN",
        "blocks": blocks,
        "reason": reason,
    }


def build_dryrun_blueprint(root: Path = ROOT, out_path: Optional[Path] = None) -> Dict[str, Any]:
    target = out_path or (root / "dashboard" / "data" / "dryrun_blueprint_cn.json")
    pend_p = root / "a_ledger_pending_orders.csv"
    pos_p = root / "a_ledger_positions.csv"
    today_str = datetime.now(BJ_TZ).strftime("%Y-%m-%d")

    entry_dates: Dict[str, str] = {}
    open_rows: List[dict] = []
    if pos_p.exists():
        try:
            pdf = pd.read_csv(pos_p)
            if not pdf.empty and "status" in pdf.columns:
                pdf = pdf[pdf["status"].astype(str).str.upper() == "OPEN"]
            for _, r in pdf.iterrows():
                tk = str(r.get("ticker") or "").upper()
                entry_dates[tk] = str(r.get("entry_date") or "")[:10]
                open_rows.append(r.to_dict())
        except Exception:
            pass

    blueprints: List[dict] = []
    mode_label = "LIVE_PENDING_QUEUE"
    if pend_p.exists():
        try:
            df = pd.read_csv(pend_p)
            act = df[df["status"] == "PENDING_NEXT_OPEN"] if ("status" in df.columns and not df.empty) else pd.DataFrame()
            for _, r in act.iterrows():
                tk = str(r.get("ticker") or "").upper()
                blueprints.append(simulate_order_blueprint(
                    ticker=tk,
                    name=str(r.get("name") or tk),
                    side=str(r.get("side") or "BUY"),
                    shares=int(float(r.get("shares") or 0)),
                    ref_px=float(r.get("reference_price") or 0.0),
                    entry_date=entry_dates.get(tk),
                    exec_date=str(r.get("eligible_execution_date") or today_str),
                    reason=str(r.get("reason") or "待执行挂单预演"),
                ))
        except Exception:
            pass

    # If no active pending orders today, emit a read-only rebalance rehearsal over top 5 live positions
    if not blueprints and open_rows:
        mode_label = "IDLE_REHEARSAL_SIM"
        for r in open_rows[:5]:
            tk = str(r.get("ticker") or "").upper()
            sh = max(100, (int(float(r.get("shares") or 100)) // 200) * 100 or 100)
            blueprints.append(simulate_order_blueprint(
                ticker=tk,
                name=str(r.get("name") or tk),
                side="BUY" if au.is_etf(tk) else "SELL",
                shares=sh,
                ref_px=float(r.get("last_price") or r.get("entry_price") or 0.0),
                entry_date=entry_dates.get(tk),
                exec_date=today_str,
                reason="空挂单日只读演练（不下单）",
            ))

    payload = {
        "schema_version": "cn_qmt_dryrun.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "broker_mode": "READ_ONLY_DRY_RUN (未连接真实 QMT/PTrade 柜台)",
        "blueprint_mode": mode_label,
        "orders_count": len(blueprints),
        "ready_count": sum(1 for x in blueprints if x["status"] == "READY_DRY_RUN"),
        "blocked_count": sum(1 for x in blueprints if x["status"] == "BLOCKED"),
        "total_est_gross_cny": round(sum(x["est_gross_cny"] for x in blueprints), 2),
        "total_est_fee_cny": round(sum(x["est_fee_cny"] for x in blueprints), 2),
        "chasing_state_machine": CHASING_STATE_MACHINE,
        "orders": blueprints,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


if __name__ == "__main__":
    out = build_dryrun_blueprint()
    print(
        f"[Dry-Run Blueprint CN] mode={out['blueprint_mode']}, orders={out['orders_count']} "
        f"(ready={out['ready_count']}, blocked={out['blocked_count']}), est_fee=¥{out['total_est_fee_cny']:.2f}"
    )
