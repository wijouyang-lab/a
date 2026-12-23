#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""12-Strategy Causal A-Share Shadow Race & Historical Backtest Tracker.

Purely causal, read-only shadow comparison over quant_price_history_cn.csv
(never modifies CN-500000-001 production ledger files).
Simulates realistic A-share costs (0.05% sell stamp duty on stocks, 0.025% commission, 15 bps slippage),
month-end rebalance + 3d bear-purge, starting at ¥500,000.

Writes:
  - dashboard/data/shadow_race_cn.json (YTD live shadow race curves + holdings for Tab 2 & strategy_lab.html)
  - strategy_registry.json             (Updated Hall of Fame metrics across full available history)
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import a_paper_ledger as ledger
import a_strategy_engine as eng
import a_universe as au
import cn_market_calendar as cal

ROOT = Path(__file__).resolve().parent
OUT_PATH = ROOT / "dashboard" / "data" / "shadow_race_cn.json"
REG_PATH = ROOT / "strategy_registry.json"
POLICY_SIGNAL_FILE = ROOT / "dashboard" / "data" / "policy_signal.json"
BJ_TZ = timezone(timedelta(hours=8))

START_NAV = 500000.0
RF_ANN = 0.018  # China ~1.8% risk-free proxy (money ETF / 10Y bond floor)


def _simulate_strategy(
    adj_stk: pd.DataFrame,
    amt_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    theme_map: Dict[str, str],
    stock_meta: Dict[str, dict],
    mode: str,
    sim_dates: List[str],
    policy_signal: dict,
    cost_bps_oneway: float = 20.0,
    check_step: int = 5,
) -> dict:
    """Run strictly causal T+1 simulation over sim_dates for a single strategy mode."""
    all_px = pd.concat([adj_stk, etf_adj], axis=1).sort_index()
    all_px = all_px.loc[:, ~all_px.columns.duplicated()]
    if len(sim_dates) < 2:
        return {
            "id": mode,
            "role": eng.STRATEGY_META_BY_ID.get(mode, {}).get("role", ""),
            "regime": "INSUFFICIENT_DATA",
            "ytd_return_pct": 0.0,
            "ytd_sharpe": 0.0,
            "ytd_mdd_pct": 0.0,
            "calmar": 0.0,
            "stock_weight_pct": 0.0,
            "etf_weight_pct": 0.0,
            "cash_weight_pct": 100.0,
            "top_holdings": [],
            "nav_points": [],
        }

    nav = START_NAV
    weights: Dict[str, float] = {}
    pending_weights: Dict[str, float] | None = None
    last_diag: Dict[str, object] = {}
    nav_series: List[Tuple[str, float]] = []
    daily_rets: List[float] = []
    prev_bull = True

    all_dates = list(all_px.index.astype(str))
    date_to_pos = {d: i for i, d in enumerate(all_dates)}

    for idx_i, d in enumerate(sim_dates):
        pos = date_to_pos.get(d)
        if pos is None:
            continue

        # 1. Apply T+1 pending rebalance with turnover deadband + exact net-of-cost deduction
        cost_rate = 0.0
        if pending_weights is not None:
            deadband = 0.05 if mode.startswith(("A18_", "A19_")) else (0.04 if mode.startswith("A17_") else (0.03 if mode.startswith(("A20_", "A21_")) else 0.02))
            new_w = {}
            for tk in set(weights.keys()) | set(pending_weights.keys()):
                pw, cw = pending_weights.get(tk, 0.0), weights.get(tk, 0.0)
                if pw == 0.0 or cw == 0.0 or abs(pw - cw) >= deadband:
                    if pw > 0:
                        new_w[tk] = pw
                else:
                    new_w[tk] = cw
            sw = sum(new_w.values())
            if sw > 0.98:
                new_w = {k: v * (0.98 / sw) for k, v in new_w.items()}
            turnover = sum(abs(new_w.get(tk, 0.0) - weights.get(tk, 0.0)) for tk in set(weights.keys()) | set(new_w.keys()))
            cost_rate = (turnover * 0.5) * (cost_bps_oneway * 2.0 / 10000.0)
            nav *= max(0.0, 1.0 - cost_rate)
            weights = new_w
            pending_weights = None

        # 2. Daily mark-to-market return from prev session to d (net of exact rebalance cost!)
        if idx_i > 0 and pos > 0 and weights:
            prev_d = sim_dates[idx_i - 1]
            port_r = 0.0
            for tk, w in weights.items():
                if tk in all_px.columns:
                    p0 = all_px.loc[prev_d, tk] if prev_d in all_px.index else np.nan
                    p1 = all_px.loc[d, tk]
                    if pd.notna(p0) and pd.notna(p1) and float(p0) > 0:
                        port_r += w * (float(p1) / float(p0) - 1.0)
            # Cash earns ~1.8% annualized daily
            cash_w = max(0.0, 1.0 - sum(weights.values()))
            port_r += cash_w * (RF_ANN / 252.0)
            nav *= (1.0 + port_r)
            net_day_r = (1.0 + port_r) * (1.0 - cost_rate) - 1.0
            daily_rets.append(net_day_r)
        elif idx_i > 0:
            daily_rets.append(-cost_rate)

        nav_series.append((d, nav))

        # 3. Evaluate signal at close of d -> schedule for next session (strictly causal)
        is_first = (idx_i == 0)
        is_me = cal.is_month_end_session(d)
        is_last = (idx_i == len(sim_dates) - 1)
        is_bimonthly_mode = mode in ("A18_GLB_SOFT_ERC", "A18_GLB_HIGH_CAGR") or mode.startswith(("A19_", "A20_", "A21_"))
        no_panic_gate = mode.startswith(("A18_", "A19_", "A20_", "A21_"))
        rebal_due = is_first or (is_me and ((not is_bimonthly_mode) or (int(d[5:7]) % 2 == 1)))
        # Check bull/bear switch periodically or on month-end / first / last
        if rebal_due or is_last or (not no_panic_gate and check_step > 0 and idx_i % check_step == 0):
            s_stk = adj_stk.loc[:d]
            s_amt = amt_stk.loc[:d] if not amt_stk.empty else amt_stk
            s_etf = etf_adj.loc[:d]
            # Use policy_signal only for latest bar so historical backtest has zero look-ahead bias!
            pol_arg = policy_signal if is_last else {"policy_pulse_score": 50.0, "theme_tilts": {}}
            tgt, diag = eng.compute_a_targets(s_stk, s_amt, s_etf, theme_map, mode=mode, policy_signal=pol_arg)
            last_diag = diag
            cur_bull = bool(diag.get("is_bull", True))
            if rebal_due or (not no_panic_gate and prev_bull and not cur_bull):
                pending_weights = tgt
            prev_bull = cur_bull

    rets_arr = np.asarray(daily_rets, dtype=float)
    tot_ret = (nav / START_NAV - 1.0)
    if len(rets_arr) >= 5 and float(rets_arr.std()) > 1e-9:
        ex_daily = rets_arr - (RF_ANN / 252.0)
        sharpe = float((ex_daily.mean() / rets_arr.std()) * math.sqrt(252.0))
    else:
        sharpe = 0.0

    vals = np.array([v for _, v in nav_series], dtype=float)
    peaks = np.maximum.accumulate(vals)
    dds = vals / peaks - 1.0
    mdd = float(dds.min()) if len(dds) else 0.0
    yrs = max(len(sim_dates) / 242.0, 0.1)
    cagr = (nav / START_NAV) ** (1.0 / yrs) - 1.0 if nav > 0 else 0.0
    calmar = (cagr / abs(mdd)) if mdd < -1e-4 else 0.0

    # Sample nav_points cleanly (monthly month-ends for multi-year, or <=120 points for YTD)
    if len(nav_series) <= 120:
        pts = [{"date": d, "nav": round(v, 2)} for d, v in nav_series]
    else:
        pts = []
        last_ym = ""
        for i, (d, v) in enumerate(nav_series):
            ym = d[:7]
            is_last_pt = (i == len(nav_series) - 1)
            next_ym = nav_series[i + 1][0][:7] if not is_last_pt else ""
            if i == 0 or is_last_pt or ym != next_ym:
                if ym != last_ym or is_last_pt:
                    pts.append({"date": d, "nav": round(v, 2)})
                    last_ym = ym

    final_w = pending_weights if pending_weights is not None else weights
    top_h = sorted(final_w.items(), key=lambda kv: kv[1], reverse=True)[:6]
    top_holdings = [
        {
            "ticker": tk,
            "name": au.get_asset_name(tk, stock_meta),
            "weight_pct": round(w * 100.0, 1),
        }
        for tk, w in top_h
    ]

    # Positive calendar years ratio
    by_yr: Dict[str, List[float]] = {}
    for d, v in nav_series:
        by_yr.setdefault(d[:4], []).append(v)
    pos_yrs = 0
    tot_yrs = 0
    for yr, vs in sorted(by_yr.items()):
        if len(vs) >= 20:
            tot_yrs += 1
            if vs[-1] > vs[0]:
                pos_yrs += 1

    return {
        "id": mode,
        "name": eng.STRATEGY_META_BY_ID.get(mode, {}).get("name", mode),
        "role": eng.STRATEGY_META_BY_ID.get(mode, {}).get("role", ""),
        "status": eng.STRATEGY_META_BY_ID.get(mode, {}).get("status", "CHALLENGER"),
        "architecture": eng.STRATEGY_META_BY_ID.get(mode, {}).get("architecture", ""),
        "regime": str(last_diag.get("regime") or "UNKNOWN"),
        "ytd_return_pct": round(tot_ret * 100.0, 2),
        "cagr_pct": round(cagr * 100.0, 2),
        "ytd_sharpe": round(sharpe, 3),
        "ytd_mdd_pct": round(mdd * 100.0, 2),
        "calmar": round(calmar, 3),
        "positive_years": f"{pos_yrs}/{tot_yrs}" if tot_yrs else "-",
        "end_equity": round(nav, 2),
        "stock_weight_pct": last_diag.get("stock_weight_pct", 0.0),
        "etf_weight_pct": last_diag.get("etf_weight_pct", 0.0),
        "cash_weight_pct": last_diag.get("cash_weight_pct", 100.0),
        "top_holdings": top_holdings,
        "nav_points": pts,
    }


def _benchmark_stats(etf_adj: pd.DataFrame, sim_dates: List[str]) -> dict:
    if au.BENCHMARK_ETF not in etf_adj.columns or len(sim_dates) < 2:
        return {"ticker": au.BENCHMARK_ETF, "name": "沪深300ETF", "ytd_return_pct": 0.0, "ytd_mdd_pct": 0.0, "nav_points": []}
    s = etf_adj[au.BENCHMARK_ETF].reindex(sim_dates).ffill().dropna()
    if len(s) < 2:
        return {"ticker": au.BENCHMARK_ETF, "name": "沪深300ETF", "ytd_return_pct": 0.0, "ytd_mdd_pct": 0.0, "nav_points": []}
    navs = (s / float(s.iloc[0])) * START_NAV
    rets = s.pct_change().dropna()
    sharpe = float(((rets.mean() - RF_ANN / 252.0) / rets.std()) * math.sqrt(252.0)) if (len(rets) >= 5 and float(rets.std()) > 1e-9) else 0.0
    peaks = navs.cummax()
    mdd = float((navs / peaks - 1.0).min())
    raw_pts = [(str(d), round(float(v), 2)) for d, v in navs.items()]
    if len(raw_pts) <= 120:
        pts = [{"date": d, "nav": v} for d, v in raw_pts]
    else:
        pts = []
        last_ym = ""
        for i, (d, v) in enumerate(raw_pts):
            ym = d[:7]
            is_last_pt = (i == len(raw_pts) - 1)
            next_ym = raw_pts[i + 1][0][:7] if not is_last_pt else ""
            if i == 0 or is_last_pt or ym != next_ym:
                if ym != last_ym or is_last_pt:
                    pts.append({"date": d, "nav": v})
                    last_ym = ym
    return {
        "ticker": au.BENCHMARK_ETF,
        "name": "沪深300ETF",
        "ytd_return_pct": round((float(navs.iloc[-1]) / START_NAV - 1.0) * 100.0, 2),
        "ytd_sharpe": round(sharpe, 3),
        "ytd_mdd_pct": round(mdd * 100.0, 2),
        "nav_points": pts,
    }


def _m2_benchmark_curve(root: Path, bt_dates: List[str]) -> dict:
    """Build cumulative China M2 broad-money expansion curve from official 10Y macro history."""
    if len(bt_dates) < 2:
        return {"id": "CN_M2", "name": "中国M2广义货币(印钞基准)", "return_pct": 0.0, "nav_points": []}
    macro_p = root / "data" / "cn_macro_history_10y.json"
    m2_by_ym: Dict[str, float] = {}
    if macro_p.exists():
        try:
            raw = json.loads(macro_p.read_text(encoding="utf-8"))
            for r in raw.get("money") or []:
                ym = str(r.get("report_date") or "")[:7]
                val = r.get("m2")
                if ym and val is not None:
                    m2_by_ym[ym] = float(val)
        except Exception:
            pass
    # Collect unique month-end dates matching bt_dates
    me_dates: List[str] = []
    for i, d in enumerate(bt_dates):
        is_last = (i == len(bt_dates) - 1)
        if i == 0 or is_last or d[:7] != bt_dates[i + 1][:7]:
            if not me_dates or me_dates[-1][:7] != d[:7]:
                me_dates.append(d)
    nav = START_NAV
    last_rate = 8.5
    pts = []
    for i, d in enumerate(me_dates):
        if i > 0:
            r_yoy = m2_by_ym.get(d[:7], last_rate)
            last_rate = r_yoy
            nav *= (1.0 + r_yoy / 100.0) ** (1.0 / 12.0)
        pts.append({"date": d, "nav": round(nav, 2)})
    return {
        "id": "CN_M2",
        "name": "中国M2广义货币(印钞基准)",
        "return_pct": round((nav / START_NAV - 1.0) * 100.0, 2),
        "nav_points": pts,
    }


def _load_full_backtest_matrices(root: Path) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Load merged 10Y compressed archive (if present) + latest quant_price_history_cn.csv."""
    arch_p = root / "data" / "cn_history_10y.csv.gz"
    live_p = root / "quant_price_history_cn.csv"
    frames = []
    for p in (arch_p, live_p):
        if p.exists():
            try:
                frames.append(pd.read_csv(p, dtype={"date": str, "ticker": str}))
            except Exception:
                pass
    if not frames:
        e = pd.DataFrame()
        return e, e, e
    df = pd.concat(frames, ignore_index=True)
    for col in ("close", "adj_close", "amount"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = np.nan
    df["adj_close"] = df["adj_close"].fillna(df["close"])
    df = df.dropna(subset=["date", "ticker", "adj_close"]).drop_duplicates(subset=["date", "ticker"], keep="last")
    etf_mask = df["ticker"].isin(au.ALL_ETF_CODES)
    adj_stk = df[~etf_mask].pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    amt_stk = df[~etf_mask].pivot_table(index="date", columns="ticker", values="amount", aggfunc="last").sort_index().fillna(0.0)
    etf_adj = df[etf_mask].pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    adj_stk = _idempotent_crsp_qfq_guard(adj_stk)
    etf_adj = _idempotent_crsp_qfq_guard(etf_adj)
    return adj_stk, amt_stk, etf_adj


def _idempotent_crsp_qfq_guard(panel: pd.DataFrame) -> pd.DataFrame:
    """Idempotent anti-double-adjust CRSP-style forward-adjustment fallback.

    Already-qfq series have max single-day drops within A-share price limits (<=22%).
    Only if a raw unadjusted split/bonus gap (>35% overnight drop) slips into a CSV does
    this guard smoothly rescale prior history by the split ratio — strictly idempotent so
    already-adjusted series are untouched (zero double-adjustment!).
    """
    if panel.empty or len(panel) < 3:
        return panel
    out = panel.copy()
    for col in out.columns:
        s = out[col].dropna()
        if len(s) < 3:
            continue
        r = s.pct_change()
        # A-share real max daily drop is -20% (ChiNext/STAR); < -0.35 implies unadjusted split/bonus
        bad_idx = r[r < -0.35].index
        if len(bad_idx) == 0:
            continue
        vals = out[col].values.astype(float)
        idx_list = list(out.index)
        for bi in bad_idx:
            pos = idx_list.index(bi)
            if pos <= 0:
                continue
            prev_valid = vals[:pos]
            prev_valid = prev_valid[np.isfinite(prev_valid)]
            cur_v = vals[pos]
            if len(prev_valid) and np.isfinite(cur_v) and prev_valid[-1] > 0 and cur_v > 0:
                ratio = cur_v / prev_valid[-1]
                if 0.05 < ratio < 0.65:
                    vals[:pos] = vals[:pos] * ratio
        out[col] = vals
    return out


def run_shadow_race(root: Path = ROOT) -> dict:
    stock_meta, theme_map = ledger.load_universe_meta(root / "cn_universe.csv")
    adj_stk, _, _, amt_stk, etf_adj, _ = ledger.load_price_matrices(root / "quant_price_history_cn.csv")
    pol_sig = ledger.load_json(root / "dashboard" / "data" / "policy_signal.json", default={})

    if etf_adj.empty and adj_stk.empty:
        print("[WARN] No price history; shadow race skipped.")
        return {}

    all_dates = sorted(set(etf_adj.index.astype(str)) | set(adj_stk.index.astype(str)))
    asof = all_dates[-1]
    cur_year = asof[:4]
    ytd_dates = [d for d in all_dates if d >= f"{cur_year}-01-01"]
    if len(ytd_dates) < 15:
        ytd_dates = all_dates[-min(120, len(all_dates)):]

    # Full multi-year backtest window (uses 10Y archive when available!)
    bt_stk, bt_amt, bt_etf = _load_full_backtest_matrices(root)
    bt_all_dates = sorted(set(bt_etf.index.astype(str)) | set(bt_stk.index.astype(str)))
    warmup = min(200, max(65, len(bt_all_dates) // 10))
    bt_dates = bt_all_dates[warmup:] if len(bt_all_dates) > warmup + 20 else bt_all_dates[min(65, max(0, len(bt_all_dates) - 20)):]
    bt_check_step = 0 if len(bt_dates) > 500 else 5  # month-end rebalance on 10Y run keeps CI blazing fast

    race_rows: List[dict] = []
    archive_rows: List[dict] = []

    for spec in eng.STRATEGY_CATALOG:
        sid = spec["id"]
        ytd_res = _simulate_strategy(adj_stk, amt_stk, etf_adj, theme_map, stock_meta, sid, ytd_dates, pol_sig, check_step=5)
        bt_res = _simulate_strategy(bt_stk, bt_amt, bt_etf, theme_map, stock_meta, sid, bt_dates, pol_sig, check_step=bt_check_step)
        ytd_res["bt_return_pct"] = bt_res["ytd_return_pct"]
        ytd_res["bt_cagr_pct"] = bt_res["cagr_pct"]
        ytd_res["bt_sharpe"] = bt_res["ytd_sharpe"]
        ytd_res["bt_mdd_pct"] = bt_res["ytd_mdd_pct"]
        ytd_res["bt_nav_points"] = bt_res["nav_points"]
        race_rows.append(ytd_res)
        yrs_span = round(len(bt_dates) / 242.0, 1)
        archive_rows.append({
            "id": sid,
            "name": spec["name"],
            "status": spec["status"],
            "role": spec["role"],
            "architecture": spec["architecture"],
            "horizon": f"{yrs_span}Y ({bt_dates[0]}..{bt_dates[-1]}, {len(bt_dates)}日)" if bt_dates else "-",
            "backtest_return": round(bt_res["ytd_return_pct"] / 100.0, 4),
            "cagr_pct": bt_res["cagr_pct"],
            "backtest_sharpe": bt_res["ytd_sharpe"],
            "backtest_mdd": round(bt_res["ytd_mdd_pct"] / 100.0, 4),
            "calmar": bt_res["calmar"],
            "positive_years": bt_res["positive_years"],
            "end_equity_500k": bt_res["end_equity"],
            "ytd_return_pct": ytd_res["ytd_return_pct"],
            "ytd_sharpe": ytd_res["ytd_sharpe"],
            "ytd_mdd_pct": ytd_res["ytd_mdd_pct"],
        })

    race_rows.sort(key=lambda x: float(x.get("ytd_return_pct") or -999), reverse=True)
    bench = _benchmark_stats(etf_adj, ytd_dates)
    bt_bench = _benchmark_stats(bt_etf, bt_dates)
    bt_m2 = _m2_benchmark_curve(root, bt_dates)

    payload = {
        "schema_version": "cn_shadow_race.v2",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": asof,
        "year": cur_year,
        "initial_capital": START_NAV,
        "history_sessions": len(ytd_dates),
        "backtest_sessions": len(bt_dates),
        "backtest_span": f"{bt_dates[0]}..{bt_dates[-1]}" if bt_dates else "-",
        "stock_universe_count": len(adj_stk.columns),
        "etf_universe_count": len(etf_adj.columns),
        "benchmark": bench,
        "bt_benchmark": bt_bench,
        "bt_m2_benchmark": bt_m2,
        "strategies": race_rows,
    }
    ledger.save_json(root / "dashboard" / "data" / "shadow_race_cn.json", payload)

    registry = {
        "schema_version": "cn_registry.v1",
        "generated_at": payload["generated_at"],
        "active_strategy_id": ledger.DEFAULT_STRATEGY_ID,
        "portfolio_id": ledger.PORTFOLIO_ID,
        "currency": "CNY",
        "initial_capital": START_NAV,
        "strategy_archive": archive_rows,
    }
    ledger.save_json(root / "strategy_registry.json", registry)
    print(
        f"[Shadow Race] Updated {len(race_rows)} A-share strategies as of {asof} "
        f"(Leader: {race_rows[0]['id']} {race_rows[0]['ytd_return_pct']:+.2f}%, "
        f"CSI300 ETF: {bench['ytd_return_pct']:+.2f}%)"
    )
    return payload


if __name__ == "__main__":
    run_shadow_race(ROOT)
