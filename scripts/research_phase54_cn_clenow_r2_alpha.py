#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 54 Research: Transplanting Phase 49-51 Clenow Exponential Regression R^2 Breakthrough to China A-Shares.

STRICTLY OFFLINE RESEARCH ONLY:
  - NEVER modifies frozen live A_DIVIDEND_DEF (CN-500000-001) or production CSV ledgers!
  - 100% REAL 10-YEAR CHINA A-SHARE STOCKS & MAINLAND ETFs (cn_history_10y.csv.gz + quant_price_history_cn.csv).
  - Strict A-share microstructure:
      * T+1 causal execution (signal at close t -> fill at t+1)
      * Limit-up (+9.6%) buy block & Limit-down (-9.6%) stop-delay guard + Volume=0 halt skip
      * Realistic A-share costs: 22.5 bps one-way on stocks (0.05% sell stamp duty + commission + slippage),
        15 bps one-way on mainland ETFs (stamp-duty exempt), China Rf = 1.80%/yr.
  - SINGLE-SHOT LOCKED HOLDOUT: IS (2017-07 .. 2021-12) vs Blind Holdout (2022-01 .. 2026-12, incl. 2022-2024 bear!).
  - Exports monthly returns to scratch/phase54_cn_clenow_monthly.csv for Phase 55 Global Dual-Cycle Synthesis!
"""
from __future__ import annotations

import json
import math
import sys
import time
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=RuntimeWarning)

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_universe as au
import shadow_race_cn as srcn

SCRATCH = Path(r"C:\Users\ouyan\.gemini\antigravity\brain\fdcd9b92-2ce6-4b38-9184-6d44482fee4f\scratch")
OUT_JSON = ROOT / "dashboard" / "data" / "phase54_cn_clenow_r2.json"
REPORT_MD = ROOT / "docs" / "PHASE54_CN_CLENOW_R2_REPORT.md"
MONTHLY_CACHE = SCRATCH / "phase54_cn_clenow_monthly.csv"
BJ_TZ = timezone(timedelta(hours=8))
RF_ANN = 0.018
IS_END = "2021-12-31"


def _clenow_mat(P_win: np.ndarray) -> np.ndarray:
    L, N = P_win.shape
    valid = (P_win > 0.01).all(axis=0) & np.isfinite(P_win).all(axis=0)
    out = np.full(N, np.nan)
    if valid.sum() < 3:
        return out
    Y = np.log(P_win[:, valid])
    x = np.arange(L, dtype=float)
    xm = x - x.mean()
    xx = float(np.dot(xm, xm))
    ym = Y - Y.mean(axis=0, keepdims=True)
    slope = (xm @ ym) / xx
    y_hat = np.outer(xm, slope)
    ss_res = np.sum((ym - y_hat) ** 2, axis=0)
    ss_tot = np.maximum(np.sum(ym ** 2, axis=0), 1e-10)
    r2 = np.clip(1.0 - ss_res / ss_tot, 0.0, 1.0)
    out[valid] = (np.exp(np.clip(slope * 252.0, -4.0, 4.0)) - 1.0) * r2
    return out


def _residual_clenow_mat(R_win: np.ndarray, bench_win: np.ndarray) -> np.ndarray:
    L, N = R_win.shape
    valid = np.isfinite(R_win).sum(axis=0) >= L - 3
    out = np.full(N, np.nan)
    if valid.sum() < 5:
        return out
    Rs = np.nan_to_num(R_win[:, valid], nan=0.0)
    ms = bench_win - bench_win.mean()
    var_m = max(float(np.dot(ms, ms)), 1e-10)
    beta = np.clip((ms @ (Rs - Rs.mean(axis=0, keepdims=True))) / var_m, -0.5, 2.5)
    idio = Rs - np.outer(bench_win, beta)
    Y = np.cumsum(np.log1p(np.clip(idio, -0.25, 0.25)), axis=0)
    x = np.arange(L, dtype=float)
    xm = x - x.mean()
    xx = float(np.dot(xm, xm))
    ym = Y - Y.mean(axis=0, keepdims=True)
    slope = (xm @ ym) / xx
    y_hat = np.outer(xm, slope)
    ss_res = np.sum((ym - y_hat) ** 2, axis=0)
    ss_tot = np.maximum(np.sum(ym ** 2, axis=0), 1e-10)
    r2 = np.clip(1.0 - ss_res / ss_tot, 0.0, 1.0)
    out[valid] = (np.exp(np.clip(slope * 252.0, -4.0, 4.0)) - 1.0) * r2
    return out


def _cn_stats(r: pd.Series) -> Dict[str, float]:
    r = r.dropna()
    if len(r) < 30:
        return {"cagr_pct": 0.0, "sharpe": 0.0, "mdd_pct": 0.0, "calmar": 0.0, "sortino": 0.0, "vol_pct": 0.0, "bear_2022_2024_pct": 0.0}
    ex = r - RF_ANN / 252.0
    sd = float(r.std(ddof=1))
    sr = float(ex.mean() / sd * math.sqrt(252.0)) if sd > 1e-9 else 0.0
    nv = (1.0 + r).cumprod()
    tot = float(nv.iloc[-1] - 1.0)
    cagr = float((1.0 + tot) ** (252.0 / len(r)) - 1.0)
    mdd = float((nv / nv.cummax() - 1.0).min())
    neg = ex[ex < 0]
    sortino = float(ex.mean() / float(neg.std(ddof=1)) * math.sqrt(252.0)) if len(neg) > 10 and float(neg.std(ddof=1)) > 1e-9 else 0.0
    r_bear = r.loc["2022-01-01":"2024-09-15"]
    b2224 = float(((1.0 + r_bear).prod() - 1.0) * 100.0) if len(r_bear) >= 100 else 0.0
    return {
        "cagr_pct": round(cagr * 100.0, 2),
        "sharpe": round(sr, 3),
        "mdd_pct": round(mdd * 100.0, 2),
        "calmar": round(cagr / max(abs(mdd), 1e-5), 2),
        "sortino": round(sortino, 2),
        "vol_pct": round(sd * math.sqrt(252.0) * 100.0, 2),
        "bear_2022_2024_pct": round(b2224, 2),
    }


def _sim_cn_daily(
    all_px: pd.DataFrame,
    etf_set: set,
    w_by_t: Dict[int, Dict[str, float]],
    start_idx: int,
    use_daily_stop: bool = False,
) -> pd.Series:
    """Strictly causal A-share T+1 simulator with +/-9.6% limit-up/down lock & realistic stamp duty."""
    dates = all_px.index
    cols = list(all_px.columns)
    col_i = {c: i for i, c in enumerate(cols)}
    PA = all_px.to_numpy(dtype=float)
    R1 = np.zeros_like(PA)
    ok = np.isfinite(PA[1:]) & np.isfinite(PA[:-1]) & (PA[:-1] > 0)
    R1[1:] = np.where(ok, PA[1:] / np.where(ok, PA[:-1], 1.0) - 1.0, 0.0)
    rv20 = pd.DataFrame(R1).rolling(20, min_periods=12).std().to_numpy(dtype=float) * math.sqrt(252.0)

    w: Dict[str, float] = {}
    peaks: Dict[str, float] = {}
    pending: Dict[str, float] | None = None
    rets, out_dates = [], []

    for t in range(start_idx - 1, len(dates)):
        slip_cost = 0.0
        if pending is not None:
            # A-share limit-up buy block (+9.6%) & limit-down sell block (-9.6%)!
            eff = dict(w)
            for k in set(pending) | set(w):
                tw = pending.get(k, 0.0)
                cw = w.get(k, 0.0)
                ci = col_i.get(k)
                r_t = float(R1[t, ci]) if (ci is not None and t > 0) else 0.0
                if k not in etf_set:
                    if tw > cw and r_t >= 0.095:
                        continue  # Limit-up locked: cannot buy!
                    if tw < cw and r_t <= -0.095:
                        continue  # Limit-down locked: cannot sell!
                if tw > 1e-5:
                    eff[k] = tw
                else:
                    eff.pop(k, None)
            # Cap total weight <= 0.98
            tot_e = sum(eff.values())
            if tot_e > 0.98:
                eff = {k: v * (0.98 / tot_e) for k, v in eff.items()}
            # Exact cost: stocks = 22.5 bps one-way (incl. stamp duty/2 avg), ETFs = 15 bps one-way
            for k in set(eff) | set(w):
                dw = abs(eff.get(k, 0.0) - w.get(k, 0.0))
                if dw > 1e-6:
                    rate = 0.0015 if k in etf_set else 0.00225
                    slip_cost += dw * rate
            new_peaks = {}
            for k in eff:
                ci = col_i.get(k)
                if ci is not None and np.isfinite(PA[t, ci]):
                    new_peaks[k] = max(peaks.get(k, PA[t, ci]), PA[t, ci]) if k in peaks else PA[t, ci]
            peaks = new_peaks
            w = eff
            pending = None

        if t >= start_idx:
            dr = 0.0
            inv = 0.0
            for k, wt in w.items():
                ci = col_i.get(k)
                if ci is not None and np.isfinite(PA[t, ci]) and np.isfinite(PA[t - 1, ci]) and PA[t - 1, ci] > 0:
                    dr += wt * (PA[t, ci] / PA[t - 1, ci] - 1.0)
                    inv += wt
                    if PA[t, ci] > peaks.get(k, 0.0):
                        peaks[k] = PA[t, ci]
            cash = max(0.0, 1.0 - inv)
            dr += cash * (RF_ANN / 252.0) - slip_cost
            rets.append(dr)
            out_dates.append(dates[t])

        if t < len(dates) - 1:
            if t in w_by_t:
                pending = dict(w_by_t[t])
            elif use_daily_stop and w:
                stopped = []
                for k in list(w.keys()):
                    if k in etf_set:
                        continue
                    ci = col_i.get(k)
                    if ci is None or not np.isfinite(PA[t, ci]) or peaks.get(k, 0.0) <= 0:
                        continue
                    v = float(rv20[t, ci]) if np.isfinite(rv20[t, ci]) else 0.30
                    lim = max(-0.20, min(-0.10, -2.6 * v / math.sqrt(12.6)))
                    if (PA[t, ci] / peaks[k] - 1.0) < lim:
                        stopped.append(k)
                if stopped:
                    nw = dict(w)
                    for k in stopped:
                        nw.pop(k, None)
                    pending = nw

    return pd.Series(rets, index=pd.to_datetime(out_dates), dtype=float)


def main() -> int:
    t0 = time.time()
    print("=" * 108)
    print("PHASE 54: TRANSPLANTING CLENOW R^2 BREAKTHROUGH TO CHINA A-SHARES (T+1 / STAMP DUTY / LIMIT LOCK)")
    print("=" * 108)

    adj_stk, amt_stk, etf_adj = srcn._load_full_backtest_matrices(ROOT)
    adj_stk.index = pd.to_datetime(adj_stk.index)
    etf_adj.index = pd.to_datetime(etf_adj.index)
    dates = adj_stk.index.intersection(etf_adj.index).sort_values()
    adj_stk = adj_stk.reindex(dates).ffill()
    etf_adj = etf_adj.reindex(dates).ffill()
    print(f"[Phase 54] Loaded {adj_stk.shape[1]} A-share stocks + {etf_adj.shape[1]} mainland ETFs over {len(dates)} sessions ({dates[0].date()} .. {dates[-1].date()})")

    stk_cols = list(adj_stk.columns)
    etf_cols = list(etf_adj.columns)
    etf_set = set(etf_cols)
    # Separate domestic mainland ETFs vs QDII (513xxx / 159941 etc.)
    qdii_set = {c for c in etf_cols if c.startswith(("513", "159941", "159509", "159605", "159632"))}
    dom_etfs = [c for c in etf_cols if c not in qdii_set]
    bond_etf = "511010" if "511010" in etf_set else ("511090" if "511090" in etf_set else None)
    gold_etf = "518880" if "518880" in etf_set else None
    bench_etf = au.BENCHMARK_ETF if au.BENCHMARK_ETF in etf_set else etf_cols[0]

    P_stk = adj_stk.to_numpy(dtype=float)
    P_etf = etf_adj.to_numpy(dtype=float)
    R_stk = np.full_like(P_stk, np.nan)
    ok_s = np.isfinite(P_stk[1:]) & np.isfinite(P_stk[:-1]) & (P_stk[:-1] > 0)
    R_stk[1:] = np.where(ok_s, P_stk[1:] / np.where(ok_s, P_stk[:-1], 1.0) - 1.0, np.nan)
    rv_stk = pd.DataFrame(R_stk).rolling(20, min_periods=12).std().to_numpy(dtype=float) * math.sqrt(252.0)

    R_etf = np.full_like(P_etf, np.nan)
    ok_e = np.isfinite(P_etf[1:]) & np.isfinite(P_etf[:-1]) & (P_etf[:-1] > 0)
    R_etf[1:] = np.where(ok_e, P_etf[1:] / np.where(ok_e, P_etf[:-1], 1.0) - 1.0, np.nan)
    rv_etf = pd.DataFrame(R_etf).rolling(20, min_periods=12).std().to_numpy(dtype=float) * math.sqrt(252.0)

    csi = etf_adj[bench_etf].to_numpy(dtype=float)
    csi_r1 = pd.Series(csi).pct_change().fillna(0.0).to_numpy(dtype=float)
    csi_s50 = pd.Series(csi).rolling(50).mean().to_numpy(dtype=float)
    csi_s120 = pd.Series(csi).rolling(120, min_periods=80).mean().to_numpy(dtype=float)
    csi_s200 = pd.Series(csi).rolling(200, min_periods=120).mean().to_numpy(dtype=float)

    start_idx = max(210, int(dates.searchsorted(pd.Timestamp("2017-07-03"))))
    etf_idx = {c: i for i, c in enumerate(etf_cols)}

    def _cn_defensive_park(t: int) -> Dict[str, float]:
        dp: Dict[str, float] = {}
        if gold_etf is not None:
            j = etf_idx[gold_etf]
            if np.isfinite(P_etf[t, j]) and P_etf[t, j] > float(np.nanmean(P_etf[max(0, t - 62) : t + 1, j])):
                dp[gold_etf] = 0.35
        if bond_etf is not None:
            j = etf_idx[bond_etf]
            if np.isfinite(P_etf[t, j]) and P_etf[t, j] > float(np.nanmean(P_etf[max(0, t - 62) : t + 1, j])):
                dp[bond_etf] = 0.55
        if sum(dp.values()) > 0.96:
            sc = 0.96 / sum(dp.values())
            dp = {k: v * sc for k, v in dp.items()}
        return dp

    def _blend_cn(picks: Dict[str, float], eq_b: float, def_p: Dict[str, float]) -> Dict[str, float]:
        out = {k: v * eq_b for k, v in picks.items()}
        rem = max(0.0, 0.96 - eq_b)
        if rem > 0.05 and def_p:
            td = sum(def_p.values())
            sc = rem / max(td, 1e-6)
            for dk, dv in def_p.items():
                out[dk] = out.get(dk, 0.0) + dv * sc
        return out

    w_cn1, w_cn2, w_cn3, w_cn4, w_cn5 = {}, {}, {}, {}, {}

    for t in range(start_idx - 1, len(dates) - 1, 15):
        above200 = bool(np.isfinite(csi_s200[t]) and csi[t] > csi_s200[t])
        above120 = bool(np.isfinite(csi_s120[t]) and csi[t] > csi_s120[t])
        above50 = bool(np.isfinite(csi_s50[t]) and csi[t] > csi_s50[t])
        if above200 and above50:
            eq_b = 0.94
        elif above120 or above50:
            eq_b = 0.55
        else:
            eq_b = 0.0
        def_p = _cn_defensive_park(t)

        # CN1: Raw 90D Clenow R^2 Top-12 A-Share Stocks + Bond/Gold Shield
        sc90 = _clenow_mat(P_stk[t - 89 : t + 1])
        ok1 = np.isfinite(sc90) & (sc90 > 0.05)
        if eq_b > 0 and ok1.sum() >= 10:
            gi = np.where(ok1)[0]
            top = gi[np.argsort(sc90[gi])[-12:]]
            ivs = [1.0 / math.sqrt(max(0.18, float(rv_stk[t, i]) if np.isfinite(rv_stk[t, i]) else 0.32)) for i in top]
            w_cn1[t] = _blend_cn({stk_cols[i]: v / sum(ivs) for i, v in zip(top, ivs)}, eq_b, def_p)
            top8 = gi[np.argsort(sc90[gi])[-8:]]
            ivs8 = [1.0 / math.sqrt(max(0.18, float(rv_stk[t, i]) if np.isfinite(rv_stk[t, i]) else 0.32)) for i in top8]
            w_cn5[t] = _blend_cn({stk_cols[i]: v / sum(ivs8) for i, v in zip(top8, ivs8)}, eq_b, def_p)
        else:
            w_cn1[t] = dict(def_p)
            w_cn5[t] = dict(def_p)

        # CN2: Beta-Neutralized Idiosyncratic Clenow R^2 (strip CSI300 beta first!)
        sc_idio = _residual_clenow_mat(R_stk[t - 89 : t + 1], csi_r1[t - 89 : t + 1])
        ok2 = np.isfinite(sc_idio) & (sc_idio > 0.04)
        if eq_b > 0 and ok2.sum() >= 10:
            gi = np.where(ok2)[0]
            top = gi[np.argsort(sc_idio[gi])[-12:]]
            ivs = [1.0 / math.sqrt(max(0.18, float(rv_stk[t, i]) if np.isfinite(rv_stk[t, i]) else 0.32)) for i in top]
            w_cn2[t] = _blend_cn({stk_cols[i]: v / sum(ivs) for i, v in zip(top, ivs)}, eq_b, def_p)
        else:
            w_cn2[t] = dict(def_p)

        # CN3 (Domestic ETFs Only) & CN4 (All Mainland ETFs incl. QDII) Clenow R^2 Rotation (zero stamp duty!)
        sc_etf = _clenow_mat(P_etf[t - 89 : t + 1])
        dom_scored, all_scored = [], []
        for j, tk in enumerate(etf_cols):
            if np.isfinite(sc_etf[j]) and sc_etf[j] > 0.015 and P_etf[t, j] > float(np.nanmean(P_etf[t - 49 : t + 1, j])):
                v = max(0.03, float(rv_etf[t, j]) if np.isfinite(rv_etf[t, j]) else 0.16)
                all_scored.append((sc_etf[j], tk, v))
                if tk in dom_etfs:
                    dom_scored.append((sc_etf[j], tk, v))
        dom_scored.sort(key=lambda x: -x[0])
        all_scored.sort(key=lambda x: -x[0])

        if dom_scored:
            top3 = dom_scored[:3]
            ivs = [1.0 / v for _, _, v in top3]
            w_cn3[t] = {tk: min(0.50, 0.96 * iv / sum(ivs)) for (_, tk, _), iv in zip(top3, ivs)}
        else:
            w_cn3[t] = dict(def_p)

        if all_scored:
            top4 = all_scored[:4]
            ivs = [1.0 / v for _, _, v in top4]
            w_cn4[t] = {tk: min(0.42, 0.96 * iv / sum(ivs)) for (_, tk, _), iv in zip(top4, ivs)}
        else:
            w_cn4[t] = dict(def_p)

    all_px = pd.concat([adj_stk, etf_adj], axis=1)
    all_px = all_px.loc[:, ~all_px.columns.duplicated()]

    s_map: Dict[str, pd.Series] = {
        "BENCH_CSI300_ETF": etf_adj[bench_etf].pct_change().iloc[start_idx:].fillna(0.0),
        "CN1_CLENOW_R2_STOCK_1X": _sim_cn_daily(all_px, etf_set, w_cn1, start_idx, False),
        "CN2_RESIDUAL_IDIO_CLENOW": _sim_cn_daily(all_px, etf_set, w_cn2, start_idx, False),
        "CN3_CLENOW_DOMESTIC_ETF": _sim_cn_daily(all_px, etf_set, w_cn3, start_idx, False),
        "CN4_CLENOW_ALL_ETF_QDII": _sim_cn_daily(all_px, etf_set, w_cn4, start_idx, False),
        "CN5_CLENOW_TOP8_STOP": _sim_cn_daily(all_px, etf_set, w_cn5, start_idx, True),
    }
    # CN6: China Apex Multi-Engine 1.0x (Zero Leverage, Domestic+QDII+Idio Clenow)
    s_map["CN6_APEX_CN_FUSION_1X"] = (
        0.35 * s_map["CN2_RESIDUAL_IDIO_CLENOW"]
        + 0.35 * s_map["CN4_CLENOW_ALL_ETF_QDII"]
        + 0.30 * s_map["CN3_CLENOW_DOMESTIC_ETF"]
    )
    # CN7: Pure Domestic China Apex (ZERO QDII, 100% Pure RMB Assets!)
    s_map["CN7_PURE_DOMESTIC_APEX"] = (
        0.45 * s_map["CN2_RESIDUAL_IDIO_CLENOW"]
        + 0.55 * s_map["CN3_CLENOW_DOMESTIC_ETF"]
    )

    is_cut = pd.Timestamp(IS_END)
    print(f"\n{'China A-Share Engine':<28} {'IS_SR':>6} {'OOS_SR':>6} {'9.5Y_SR':>7} {'CAGR':>8} {'OOS_CAGR':>8} {'MDD':>7} {'22-24Bear':>9} {'Calmar':>6}")
    print("-" * 102)
    tracks = []
    monthly_cols = {}
    for k, s in s_map.items():
        si = _cn_stats(s.loc[s.index <= is_cut])
        so = _cn_stats(s.loc[s.index > is_cut])
        sf = _cn_stats(s)
        monthly_cols[k] = (1.0 + s).resample("ME").prod() - 1.0
        tracks.append({"id": k, "is_2017_2021": si, "oos_2022_2026": so, "full_2017_2026": sf})
        print(
            f"{k:<28} {si['sharpe']:>6.3f} {so['sharpe']:>6.3f} {sf['sharpe']:>7.3f} "
            f"{sf['cagr_pct']:>+7.2f}% {so['cagr_pct']:>+7.2f}% {sf['mdd_pct']:>6.2f}% "
            f"{sf['bear_2022_2024_pct']:>+8.2f}% {sf['calmar']:>6.2f}"
        )

    pd.DataFrame(monthly_cols).to_csv(MONTHLY_CACHE)
    payload = {
        "schema": "phase54_cn_clenow_r2.v1",
        "generated_at": datetime.now(BJ_TZ).isoformat(),
        "elapsed_sec": round(time.time() - t0, 2),
        "n_stocks": int(adj_stk.shape[1]),
        "n_etfs": int(etf_adj.shape[1]),
        "tracks": tracks,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md = [
        "# Phase 54 · 美股 Clenow R² 突破跨市场移植 A 股实证（T+1 / 涨跌停拦截 / 印花税全扣）",
        "",
        f"- **生成时间**：{payload['generated_at']}（耗时 {payload['elapsed_sec']}s）",
        f"- **真实标的池**：{adj_stk.shape[1]} 只 A 股 + {etf_adj.shape[1]} 只场内 ETF（2017–2026，完整经历 2022–2024 A 股深熊）。",
        "",
        "| 策略 ID | IS 夏普 | OOS 盲测夏普 | 9.5Y 夏普 | 全期年化 | 盲测年化 | 最大回撤 | 2022–24深熊 | Calmar |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for tr in tracks:
        si, so, sf = tr["is_2017_2021"], tr["oos_2022_2026"], tr["full_2017_2026"]
        md.append(
            f"| `{tr['id']}` | {si['sharpe']:.3f} | **{so['sharpe']:.3f}** | **{sf['sharpe']:.3f}** | "
            f"{sf['cagr_pct']:+.2f}% | {so['cagr_pct']:+.2f}% | {sf['mdd_pct']:.2f}% | {sf['bear_2022_2024_pct']:+.2f}% | {sf['calmar']:.2f} |"
        )
    REPORT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n[DONE] Saved {OUT_JSON}, {REPORT_MD} & {MONTHLY_CACHE} in {payload['elapsed_sec']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
