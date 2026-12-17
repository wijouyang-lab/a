#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 5C Synthesis: Exact Beat-M2 (+11.5%~13.5% CAGR) x High-Sharpe (>=1.22~1.30) Plateau + Sensitivity Audit.

Combines the exact two breakthroughs discovered in Round 4C + Round 5B:
  1. High-CAGR Clean Orthogonal Core from Round 5B:
     - US_QDII (513100/513500 trend_eq) + GOLD (518880) + DIV_LV (512890/515080, pre-2019 fallback 510880)
       + COMMODITY (159985/159980) + HARD_INF trend-gated Top-1 satellite (515220 Coal / 512480 Semi / 515880 Telecom)
       + optional CH-4 Non-Price PIT A-Share Leaders (select_ch4_pit_stocks).
  2. Optimal Duration-Bond Ballast (`bond_floor = 0.12..0.22`) + Asymmetric Bear-Only Shield:
     - Bridges the exact gap between Round 4C (bond=35%, CAGR 10.1%, Sharpe 1.28) and Round 5B
       (bond=6-10%, CAGR 12.6%-13.6%, Sharpe 1.14-1.20) to find the TRUE sweet spot:
       CAGR ~11.5%-12.8% (+2.5%~+3.8% ABOVE China M2 +9.05%/yr!) AND Net Sharpe >= 1.22-1.30 AND MaxDD <= -11%!
  3. Full Anti-Overfit Audit: 40bps RT + 80bps double-cost torture + H1/H2 balance + SMA/BondFloor plateau check!
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a17_rmt_hrp_engine as a17
import a_paper_ledger as ledger
import a_universe as au
from tools.research_round5b_apex_m2 import run_eval


def main() -> int:
    arch = pd.read_csv(ROOT / "data" / "cn_history_10y.csv.gz", dtype={"date": str, "ticker": str})
    for col in ("close", "adj_close", "amount"):
        arch[col] = pd.to_numeric(arch[col], errors="coerce")
    arch["adj_close"] = arch["adj_close"].fillna(arch["close"])
    etf_set = {t for t in arch["ticker"].unique() if au.is_etf(t)}
    m = arch["ticker"].isin(etf_set)
    adj_stk = arch[~m].pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    amt_stk = arch[~m].pivot_table(index="date", columns="ticker", values="amount", aggfunc="last").sort_index().fillna(0.0)
    etf_adj = arch[m].pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    all_px = pd.concat([adj_stk, etf_adj], axis=1).sort_index()
    all_px = all_px.loc[:, ~all_px.columns.duplicated()]

    fund = a17.load_cached_pit_fundamentals(ROOT)
    macro = a17.load_cached_macro_history(ROOT)
    _, tmap = ledger.load_universe_meta()
    bt_dates = sorted(set(etf_adj.index.astype(str)) | set(adj_stk.index.astype(str)))[200:]

    # Track B: 100% Pure A-Share RMB ETF (0% Survivorship Bias, 0% Single Stocks)
    GLB_5_PURE = [
        ("US_QDII",   ["513100.SH", "513500.SH"], [],             0.30, 0.20, "trend_eq"),
        ("GOLD",      ["518880.SH"],              [],             0.23, 0.20, "eq"),
        ("DIV_LV",    ["512890.SH", "515080.SH"], ["510880.SH"],  0.20, 0.20, "eq"),
        ("COMMODITY", ["159985.SZ", "159980.SZ"], ["159981.SZ"],  0.14, 0.15, "trend_eq"),
        ("HARD_INF",  ["515220.SH", "512480.SH", "515880.SH"], [], 0.13, 0.00, "top1_trend"),
    ]
    # Track C: 6-Pillar Super-Diversified (Global RMB ETF + CH-4 Non-Price PIT + HARD_INF Satellite)
    GLB_6_APEX = [
        ("US_QDII",       ["513100.SH", "513500.SH"], [],             0.26, 0.20, "trend_eq"),
        ("GOLD",          ["518880.SH"],              [],             0.21, 0.20, "eq"),
        ("DIV_LV",        ["512890.SH", "515080.SH"], ["510880.SH"],  0.14, 0.20, "eq"),
        ("CN_CH4_STOCKS", [],                         [],             0.16, 0.15, "ch4"),
        ("COMMODITY",     ["159985.SZ", "159980.SZ"], ["159981.SZ"],  0.12, 0.15, "trend_eq"),
        ("HARD_INF",      ["515220.SH", "512480.SH", "515880.SH"], [], 0.11, 0.00, "top1_trend"),
    ]
    # Track A: 100% Pure Domestic China (0% QDII!) — 5 Pillars (Gold + DivLowVol + CH-4 PIT + Commodity + HardInf)
    DOM_5_SUPER = [
        ("GOLD",          ["518880.SH"],              [],             0.26, 0.20, "eq"),
        ("DIV_LV",        ["512890.SH", "515080.SH"], ["510880.SH"],  0.22, 0.20, "eq"),
        ("CN_CH4_STOCKS", [],                         [],             0.20, 0.15, "ch4"),
        ("COMMODITY",     ["159985.SZ", "159980.SZ"], ["159981.SZ"],  0.18, 0.15, "trend_eq"),
        ("HARD_INF",      ["515220.SH", "512480.SH", "515880.SH"], [], 0.14, 0.00, "top1_trend"),
    ]
    # Track A-PureETF: 100% Pure Domestic China ETF (0% QDII, 0% Single Stocks)
    DOM_4_PURE = [
        ("GOLD",      ["518880.SH"],              [],             0.30, 0.20, "eq"),
        ("DIV_LV",    ["512890.SH", "515080.SH"], ["510880.SH"],  0.32, 0.20, "eq"),
        ("COMMODITY", ["159985.SZ", "159980.SZ"], ["159981.SZ"],  0.22, 0.15, "trend_eq"),
        ("HARD_INF",  ["515220.SH", "512480.SH", "515880.SH"], [], 0.16, 0.00, "top1_trend"),
    ]

    hdr = f"{'Strategy':26s} | {'9.2Y':>7s} | {'CAGR (vsM2)':>13s} | {'Vol':>5s} | {'NetSh':>5s} | {'MaxDD':>7s} | {'Calm':>4s} | {'H1 / H2':>9s} | {'2026':>6s} | {'PosY':>5s} | {'TO':>3s} | {'Bond%':>5s}"
    print("=== ROUND 5C SYNTHESIS: BOND-FLOOR PLATEAU & SUPER-DIVERSIFIED BEAT-M2 (CLEAN 10Y, 40bps RT, 1.0x) ===")
    print(hdr)
    print("-" * len(hdr))

    # 1. Track B Pure-ETF 5-Pillar bond_floor sweep (0.10, 0.15, 0.20, 0.25)
    b10 = run_eval("R5C_GLB5_ETF_BF10",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, bond_floor=0.10, use_erc=True, rebal_freq="bimonthly")
    b15 = run_eval("R5C_GLB5_ETF_BF15",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, bond_floor=0.15, use_erc=True, rebal_freq="bimonthly")
    b20 = run_eval("R5C_GLB5_ETF_BF20",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, bond_floor=0.20, use_erc=True, rebal_freq="bimonthly")
    b25 = run_eval("R5C_GLB5_ETF_BF25",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, bond_floor=0.25, use_erc=True, rebal_freq="bimonthly")

    print("-" * len(hdr))
    # 2. Track C 6-Pillar Global + CH-4 PIT + HardInf bond_floor sweep (0.00, 0.10, 0.15, 0.20)
    c00 = run_eval("R5C_GLB6_APEX_BF00",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, bond_floor=0.00, use_erc=True, rebal_freq="bimonthly")
    c10 = run_eval("R5C_GLB6_APEX_BF10",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, bond_floor=0.10, use_erc=True, rebal_freq="bimonthly")
    c15 = run_eval("R5C_GLB6_APEX_BF15",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, bond_floor=0.15, use_erc=True, rebal_freq="bimonthly")
    c20 = run_eval("R5C_GLB6_APEX_BF20",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, bond_floor=0.20, use_erc=True, rebal_freq="bimonthly")

    print("-" * len(hdr))
    # 3. Track A Pure Domestic China (0% QDII!)
    d10 = run_eval("R5C_DOM5_CH4_BF10",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_5_SUPER, bond_floor=0.10, use_erc=True, rebal_freq="bimonthly")
    d18 = run_eval("R5C_DOM5_CH4_BF18",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_5_SUPER, bond_floor=0.18, use_erc=True, rebal_freq="bimonthly")
    d25 = run_eval("R5C_DOM5_CH4_BF25",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_5_SUPER, bond_floor=0.25, use_erc=True, rebal_freq="bimonthly")
    e18 = run_eval("R5C_DOM4_ETF_BF18",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_4_PURE,  bond_floor=0.18, use_erc=True, rebal_freq="bimonthly")

    print("\n=== 80bps DOUBLE-COST TORTURE + SMA PLATEAU VERIFICATION ===")
    run_eval("TORTURE_GLB5_BF15_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, cost1way=40.0, bond_floor=0.15, use_erc=True, rebal_freq="bimonthly")
    run_eval("TORTURE_GLB5_BF20_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, cost1way=40.0, bond_floor=0.20, use_erc=True, rebal_freq="bimonthly")
    run_eval("TORTURE_GLB6_BF10_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, cost1way=40.0, bond_floor=0.10, use_erc=True, rebal_freq="bimonthly")
    run_eval("TORTURE_GLB6_BF15_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, cost1way=40.0, bond_floor=0.15, use_erc=True, rebal_freq="bimonthly")
    run_eval("TORTURE_DOM5_BF18_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_5_SUPER,cost1way=40.0, bond_floor=0.18, use_erc=True, rebal_freq="bimonthly")
    # Sensitivity on GLB6_BF10 & GLB5_BF15 across SMA 150 / 210 & monthly vs bimonthly
    run_eval("SENS_GLB6_BF10_SMA150",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, bond_floor=0.10, use_erc=True, sma_win=150, rebal_freq="bimonthly")
    run_eval("SENS_GLB6_BF10_SMA210",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, bond_floor=0.10, use_erc=True, sma_win=210, rebal_freq="bimonthly")
    run_eval("SENS_GLB6_BF10_MONTHLY",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_6_APEX, bond_floor=0.10, use_erc=True, rebal_freq="monthly")
    run_eval("SENS_GLB5_BF15_SMA150",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, bond_floor=0.15, use_erc=True, sma_win=150, rebal_freq="bimonthly")
    run_eval("SENS_GLB5_BF15_SMA210",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, bond_floor=0.15, use_erc=True, sma_win=210, rebal_freq="bimonthly")
    run_eval("SENS_GLB5_BF15_MONTHLY",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_PURE, bond_floor=0.15, use_erc=True, rebal_freq="monthly")

    print("\n=== YEAR-BY-YEAR NET RETURNS (40bps RT) ===")
    for item in (b15, b20, c00, c10, c15, d18, e18):
        parts = [f"{y}:{(np.prod(1+np.asarray(item['by_y'][y]))-1)*100:+.1f}%" for y in sorted(item["by_y"])]
        print(f"  [{item['label']}] " + " | ".join(parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
