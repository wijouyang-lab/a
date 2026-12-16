#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 3: High-CAGR Pareto Frontier + 80bps Cost Torture + Parameter Plateau + Year-by-Year Audit."""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_paper_ledger as ledger
import a_universe as au
import cn_market_calendar as cal
from tools.research_alpha_sharpe12 import (
    RF_ANN,
    get_macro_regime_score,
    get_pit_fundamental_snapshot,
    load_macro_state_series,
    load_pit_fundamentals,
)
from tools.research_round2_breakthrough import build_bucket_weights, run_backtest


def year_by_year_audit(
    label: str,
    adj_stk: pd.DataFrame,
    raw_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_by_tk: Dict[str, pd.DataFrame],
    macro: dict,
    theme_map: Dict[str, str],
    bt_dates: List[str],
    bucket_specs,
    method: str,
    rate_carry_floor: float,
    max_bucket_w: float,
    deadband: float = 0.03,
    cost_bps_oneway: float = 20.0,
) -> None:
    all_px = pd.concat([adj_stk, etf_adj], axis=1).sort_index()
    all_px = all_px.loc[:, ~all_px.columns.duplicated()]
    weights: Dict[str, float] = {}
    pending: Optional[Dict[str, float]] = None
    daily: List[Tuple[str, float]] = []

    for i, d in enumerate(bt_dates):
        if pending is not None:
            new_w = {}
            for tk in set(weights) | set(pending):
                pw, cw = pending.get(tk, 0.0), weights.get(tk, 0.0)
                if pw == 0.0 or cw == 0.0 or abs(pw - cw) >= deadband:
                    if pw > 0: new_w[tk] = pw
                else:
                    new_w[tk] = cw
            sw = sum(new_w.values())
            if sw > 0.98:
                new_w = {k: v * (0.98 / sw) for k, v in new_w.items()}
            to = sum(abs(new_w.get(k, 0.0) - weights.get(k, 0.0)) for k in set(weights) | set(new_w))
            cost = (to * 0.5) * (cost_bps_oneway * 2.0 / 10000.0)
            weights = new_w
            pending = None
        else:
            cost = 0.0

        if i > 0 and weights:
            prev_d = bt_dates[i - 1]
            pr = 0.0
            for tk, w in weights.items():
                if tk in all_px.columns:
                    p0, p1 = all_px.loc[prev_d, tk], all_px.loc[d, tk]
                    if pd.notna(p0) and pd.notna(p1) and float(p0) > 0:
                        pr += w * (float(p1) / float(p0) - 1.0)
            pr += max(0.0, 1.0 - sum(weights.values())) * (RF_ANN / 252.0)
            daily.append((d, (1.0 + pr) * (1.0 - cost) - 1.0))
        elif i > 0:
            daily.append((d, -cost))

        if i == 0 or cal.is_month_end_session(d):
            fsnap = get_pit_fundamental_snapshot(fund_by_tk, d)
            mst = get_macro_regime_score(macro, d)
            pending = build_bucket_weights(
                etf_adj.loc[:d], adj_stk.loc[:d], raw_stk.loc[:d], fsnap, mst, theme_map,
                bucket_specs=bucket_specs, method=method, min_trend=0.0,
                rate_carry_floor=rate_carry_floor, use_kalman=True, max_bucket_w=max_bucket_w,
            )

    by_y: Dict[str, List[float]] = {}
    for d, r in daily:
        by_y.setdefault(d[:4], []).append(r)
    parts = []
    for y in sorted(by_y.keys()):
        yr_r = (float(np.prod(1.0 + np.asarray(by_y[y]))) - 1.0) * 100.0
        parts.append(f"{y}:{yr_r:+.1f}%")
    print(f"  [Yearly {label}] " + " | ".join(parts))


def main() -> int:
    arch = pd.read_csv(ROOT / "data" / "cn_history_10y.csv.gz", dtype={"date": str, "ticker": str})
    for col in ("close", "adj_close"):
        arch[col] = pd.to_numeric(arch[col], errors="coerce")
    arch["adj_close"] = arch["adj_close"].fillna(arch["close"])
    extra_etfs = {"513500.SH", "513030.SH", "513520.SH", "510900.SH", "511380.SH"}
    etf_set = au.ALL_ETF_CODES | extra_etfs
    etf_mask = arch["ticker"].isin(etf_set)

    adj_stk = arch[~etf_mask].pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    raw_stk = arch[~etf_mask].pivot_table(index="date", columns="ticker", values="close", aggfunc="last").sort_index()
    etf_adj = arch[etf_mask].pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()

    fund_by_tk = load_pit_fundamentals(ROOT / "data" / "cn_fundamentals_pit.csv.gz")
    macro = load_macro_state_series(ROOT / "data" / "cn_macro_history_10y.json")
    _, theme_map = ledger.load_universe_meta()

    all_dates = sorted(set(etf_adj.index.astype(str)) | set(adj_stk.index.astype(str)))
    bt_dates = all_dates[200:]

    DOM_HYBRID_BUCKETS = [
        ("RATES", ["511010.SH", "511260.SH", "511090.SH"], 0.28),
        ("GOLD", ["518880.SH"], 0.24),
        ("DIV_DEF", ["512890.SH", "510880.SH"], 0.18),
        ("CN_PIT_STOCKS", [], 0.18),
        ("COMMODITY", ["159985.SZ", "159980.SZ", "159981.SZ"], 0.12),
    ]
    GLOBAL_ETF_BUCKETS = [
        ("RATES", ["511010.SH", "511260.SH", "511090.SH"], 0.26),
        ("GOLD", ["518880.SH"], 0.22),
        ("GLOBAL_QDII", ["513500.SH", "513100.SH", "513030.SH", "513520.SH"], 0.24),
        ("DIV_DEF", ["512890.SH", "510880.SH"], 0.16),
        ("COMMODITY", ["159985.SZ", "159980.SZ", "159981.SZ"], 0.12),
    ]
    GLOBAL_HYBRID_BUCKETS = [
        ("RATES", ["511010.SH", "511260.SH", "511090.SH"], 0.24),
        ("GOLD", ["518880.SH"], 0.21),
        ("GLOBAL_QDII", ["513500.SH", "513100.SH", "513030.SH", "513520.SH"], 0.22),
        ("CN_PIT_STOCKS", [], 0.15),
        ("DIV_DEF", ["512890.SH", "510880.SH"], 0.10),
        ("COMMODITY", ["159985.SZ", "159980.SZ", "159981.SZ"], 0.08),
    ]

    print(f"=== ROUND 3 PARETO & STRESS AUDIT (9.2Y {bt_dates[0]}..{bt_dates[-1]}) ===")
    print(f"{'Strategy':26s} | {'9.2Y':>7s} | {'CAGR':>6s} | {'Sharpe':>6s} | {'Sortin':>6s} | {'MaxDD':>7s} | {'Calm':>5s} | {'H1 Sh':>5s} | {'H2 Sh':>5s} | {'2026':>7s} | {'PosY':>5s} | {'TO/y':>4s}")
    print("-" * 126)

    # 1. Higher-CAGR Pareto (cap max_bucket_w=0.45 so Bonds don't take 65%!)
    run_backtest("GLB_HRP_ETF_CAP45", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_ETF_BUCKETS, method="bucket_hrp", rate_carry_floor=0.20, max_bucket_w=0.45)
    run_backtest("GLB_HRP_PIT_CAP45", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_HYBRID_BUCKETS, method="bucket_hrp", rate_carry_floor=0.20, max_bucket_w=0.45)
    run_backtest("GLB_HRP_PIT_CAP40", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_HYBRID_BUCKETS, method="bucket_hrp", rate_carry_floor=0.15, max_bucket_w=0.40)
    run_backtest("DOM_ERC_PIT_CAP45", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, DOM_HYBRID_BUCKETS, method="bucket_erc", rate_carry_floor=0.20, max_bucket_w=0.45)
    run_backtest("DOM_HRP_PIT_CAP45", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, DOM_HYBRID_BUCKETS, method="bucket_hrp", rate_carry_floor=0.20, max_bucket_w=0.45)

    # 2. Double-Cost Torture Test (40bps one-way = 80bps round-trip!!) + Deadband 4%
    print("\n--- 80bps Round-Trip Torture & Parameter Plateau Check ---")
    run_backtest("GLB_HRP_ETF_80BPS_TORT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_ETF_BUCKETS, method="bucket_hrp", rate_carry_floor=0.25, max_bucket_w=0.65, cost_bps_oneway=40.0)
    run_backtest("GLB_HRP_PIT_80BPS_TORT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_HYBRID_BUCKETS, method="bucket_hrp", rate_carry_floor=0.25, max_bucket_w=0.65, cost_bps_oneway=40.0)
    run_backtest("DOM_ERC_PIT_80BPS_TORT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, DOM_HYBRID_BUCKETS, method="bucket_erc", rate_carry_floor=0.25, max_bucket_w=0.65, cost_bps_oneway=40.0)
    run_backtest("GLB_HRP_ETF_NOKALMAN", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_ETF_BUCKETS, method="bucket_hrp", rate_carry_floor=0.25, max_bucket_w=0.65, use_kalman=False)
    run_backtest("GLB_HRP_ETF_DB5", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_ETF_BUCKETS, method="bucket_hrp", rate_carry_floor=0.25, max_bucket_w=0.65, deadband=0.05)

    print("\n--- Year-by-Year Calendar Returns (Net of 40bps RT) ---")
    year_by_year_audit("GLB_HRP_ETF", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_ETF_BUCKETS, "bucket_hrp", 0.25, 0.65)
    year_by_year_audit("GLB_HRP_PIT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_HYBRID_BUCKETS, "bucket_hrp", 0.25, 0.65)
    year_by_year_audit("DOM_ERC_PIT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, DOM_HYBRID_BUCKETS, "bucket_erc", 0.25, 0.65)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
