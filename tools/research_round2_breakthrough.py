#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 2 Breakthrough Research: Breaking Sharpe > 1.20 on BOTH H1 (2017-2021) & H2 (2022-2026)!

Key Mathematical & Non-Price Innovations tested:
  1. True Orthogonal Macro-Bucket Risk Budgeting (Rates / Gold / CN-Value-Quality / Commodities / Global-QDII)
     — solves correlated-duplicate dilution in naive asset-level ERC/HRP!
  2. Non-Price Cash-Flow Yield & Shareholder Yield PIT A-Share Alpha:
     OCF/Price + Dividend Yield + EP + BP + Quality (ROE, OCF/EPS) + Low-IVOL + Skip-5d Trend
     (macro-conditioned on CN10Y yield & PMI so it adapts across 2017-2021 Growth AND 2022-2026 Asset-Shortage!)
  3. Black-Litterman / Trend-Tilted RMT-Denoised Asymmetric Semi-Covariance Optimization
  4. Rate-Cycle Bond Duration Switch (CN10Y 63d yield change + 10Y-2Y curve slope -> 30Y/10Y/5Y bond vs 511990 cash)
  5. Turnover Deadband (3%) to slash real A-share execution drag (40bps RT cost).

Tests BOTH Track A (Pure Domestic China, 0% QDII) AND Track B (A-Share Account All-Weather with RMB QDII ETFs),
plus Pure-ETF (0% single-stock survivorship bias) variants!
"""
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
import a_strategy_engine as eng
import a_universe as au
import cn_market_calendar as cal
from tools.research_alpha_sharpe12 import (
    RF_ANN,
    SAFE,
    get_macro_regime_score,
    get_pit_fundamental_snapshot,
    load_macro_state_series,
    load_pit_fundamentals,
    multi_horizon_tsmom_signal,
    rmt_clean_cov,
    solve_erc_weights,
    solve_hrp_weights,
)


def _kalman_trend_score(s: pd.Series) -> float:
    """1D Local-Linear-Trend Kalman Filter velocity normalized by innovation volatility -> [-1, +1]."""
    arr = s.tail(140).dropna().to_numpy(dtype=float)
    if len(arr) < 40 or np.any(arr <= 0):
        return 0.0
    y = np.log(arr)
    # State x = [level, velocity], Q = diag(q_l, q_v), R = obs_var
    r_var = float(np.var(np.diff(y))) + 1e-8
    q_l = 0.05 * r_var
    q_v = 0.002 * r_var
    F = np.array([[1.0, 1.0], [0.0, 0.98]])
    Q = np.array([[q_l, 0.0], [0.0, q_v]])
    x = np.array([y[0], 0.0])
    P = np.eye(2) * r_var
    for obs in y[1:]:
        x_p = F @ x
        P_p = F @ P @ F.T + Q
        innov = obs - x_p[0]
        S = P_p[0, 0] + r_var
        K = P_p[:, 0] / S
        x = x_p + K * innov
        P = (np.eye(2) - np.outer(K, np.array([1.0, 0.0]))) @ P_p
    vel_ann = x[1] * 252.0
    vol_ann = math.sqrt(r_var * 252.0)
    return float(math.tanh(0.90 * (vel_ann / max(vol_ann, 0.03))))


def _hurst_exponent(s: pd.Series) -> float:
    """Variance-ratio / R-S proxy for Hurst exponent H in [0.2, 0.85] (H>0.5 trending, H<0.5 mean-reverting)."""
    arr = s.tail(128).dropna().to_numpy(dtype=float)
    if len(arr) < 64 or np.any(arr <= 0):
        return 0.5
    r1 = np.diff(np.log(arr))
    v1 = float(np.var(r1))
    if v1 < 1e-12:
        return 0.5
    lags = [2, 4, 8, 16]
    xs, ys = [], []
    for k in lags:
        rk = np.log(arr[k:]) - np.log(arr[:-k])
        vk = float(np.var(rk))
        if vk > 1e-12:
            xs.append(math.log(k))
            ys.append(math.log(vk))
    if len(xs) < 2:
        return 0.5
    slope = float(np.polyfit(xs, ys, 1)[0])
    return float(np.clip(0.5 * slope, 0.25, 0.80))


def _combined_trend(s: pd.Series) -> float:
    """Blend Multi-Horizon Sigmoid TSMOM + Kalman Trend Velocity (Hurst-damped when noisy)."""
    t1 = multi_horizon_tsmom_signal(s)
    t2 = _kalman_trend_score(s)
    h = _hurst_exponent(s)
    # Gently damp weak signals in mean-reverting regimes (H < 0.45)
    h_mult = float(np.clip(0.75 + 0.50 * (h - 0.45), 0.70, 1.15))
    return float(np.clip((0.60 * t1 + 0.40 * t2) * h_mult, -1.0, 1.0))


def select_macro_adaptive_pit_stocks(
    adj_stk: pd.DataFrame,
    raw_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_snap: Dict[str, dict],
    macro_st: Dict[str, float],
    theme_map: Dict[str, str],
    top_n: int = 12,
) -> Dict[str, float]:
    """Macro-Adaptive Non-Price PIT Fundamental + Cash-Flow/Dividend Yield + Low-IVOL Stock Sleeve.

    Automatically tilts between:
      - Cash-Flow Yield (OCF/Price) + Dividend Yield + Value (EP/BP) + Low-IVOL in deflation/asset-shortage
      - Quality (ROE/GM) + Earnings Acceleration (SUE) + Momentum in expansion/reflation
    """
    if adj_stk.empty or len(adj_stk) < 90:
        return {}
    rets = adj_stk.pct_change()
    b_ret = etf_adj["510300.SH"].pct_change().reindex(rets.index).fillna(0.0) if "510300.SH" in etf_adj.columns else pd.Series(0.0, index=rets.index)

    # Macro style dial: 0 = deep asset-shortage (favor CashFlow/Div/Value), 1 = expansion (favor ROE/Growth/Mom)
    pmi = float(macro_st.get("pmi_mfg", 50.0))
    m1m2 = float(macro_st.get("m1_m2_chg3", 0.0))
    growth_tilt = float(np.clip(0.35 + 0.20 * math.tanh((pmi - 50.2) / 1.5) + 0.15 * math.tanh(m1m2 / 2.5), 0.15, 0.65))
    value_cf_tilt = 1.0 - growth_tilt

    rows = []
    for tk in adj_stk.columns:
        s = adj_stk[tk].dropna()
        if len(s) < 90:
            continue
        last_adj = float(s.iloc[-1])
        last_raw = float(raw_stk[tk].dropna().iloc[-1]) if (tk in raw_stk.columns and not raw_stk[tk].dropna().empty) else last_adj
        if last_raw <= 2.5:
            continue
        r20 = float(s.iloc[-1] / s.iloc[-21] - 1.0)
        if r20 > 0.38:
            continue
        sma120 = float(s.tail(min(120, len(s))).mean())
        if last_adj < sma120 * 0.94:
            continue

        r_tk = rets[tk].tail(60).dropna()
        if len(r_tk) < 40:
            continue
        vol60 = float(r_tk.std() * math.sqrt(252.0))
        if not math.isfinite(vol60) or vol60 < 0.05:
            continue
        aligned_b = b_ret.reindex(r_tk.index).fillna(0.0)
        bv = float(aligned_b.var())
        beta = float(np.cov(r_tk, aligned_b)[0, 1] / bv) if bv > 1e-10 else 1.0
        idio_vol = float((r_tk - beta * aligned_b).std() * math.sqrt(252.0))

        px_lag5 = float(s.iloc[-6])
        r63 = px_lag5 / float(s.iloc[-64]) - 1.0
        r126 = px_lag5 / float(s.iloc[-min(127, len(s))]) - 1.0
        mom_adj = (0.50 * r63 + 0.50 * r126) / max(vol60, 0.12)

        fs = fund_snap.get(tk) or {}
        roe = fs.get("roe_ann", np.nan)
        cf_q = fs.get("cf_qual", np.nan)
        np_yoy = fs.get("np_yoy", np.nan)
        np_qoq = fs.get("np_qoq", np.nan)
        eps = fs.get("eps_ann", np.nan)
        bps = fs.get("bps", np.nan)
        div_y = fs.get("div_yield", np.nan)
        ep = (eps / last_raw) if (math.isfinite(eps) and last_raw > 0) else np.nan
        bp = (bps / last_raw) if (math.isfinite(bps) and last_raw > 0) else np.nan
        # Free-cash-flow / operating-cash-flow yield approximation: (cf_qual * eps) / price
        ocf_y = (cf_q * eps / last_raw) if (math.isfinite(cf_q) and math.isfinite(eps) and eps > 0 and last_raw > 0) else np.nan

        rows.append({
            "ticker": tk, "theme": theme_map.get(tk, "其他行业"),
            "roe": roe, "cf_q": cf_q, "np_yoy": np_yoy, "np_qoq": np_qoq,
            "ep": ep, "bp": bp, "ocf_y": ocf_y, "div_y": div_y,
            "mom_adj": mom_adj, "neg_idio": -idio_vol,
        })

    if len(rows) < 5:
        return {}
    df = pd.DataFrame(rows)

    def _z(col: pd.Series) -> pd.Series:
        valid = col.dropna()
        if len(valid) < 5 or float(valid.std()) < 1e-9:
            return pd.Series(0.0, index=col.index)
        filled = col.fillna(float(valid.median()))
        return ((filled - float(filled.mean())) / max(float(filled.std()), 1e-9)).clip(-3.0, 3.0)

    # Value + Cash-Flow + Dividend + Low-IVOL pillar (crushes 2022-2026 A-share asset shortage!)
    p_val_cf = (
        0.30 * _z(df["div_y"].clip(0, 12))
        + 0.25 * _z(df["ocf_y"].clip(-0.1, 0.35))
        + 0.20 * _z(df["ep"].clip(-0.1, 0.25))
        + 0.25 * _z(df["neg_idio"])
    )
    # Growth + Quality + SUE + Momentum pillar (crushes 2017-2021 expansion!)
    p_grw_q = (
        0.30 * _z(df["roe"].clip(-20, 60))
        + 0.20 * _z(df["cf_q"])
        + 0.20 * _z(df["np_yoy"].clip(-60, 150))
        + 0.10 * _z(df["np_qoq"].clip(-60, 150))
        + 0.20 * _z(df["mom_adj"])
    )
    df["score"] = value_cf_tilt * p_val_cf + growth_tilt * p_grw_q
    df = df.sort_values("score", ascending=False).reset_index(drop=True)

    picked = []
    sec_cnt: Dict[str, int] = {}
    for _, r in df.iterrows():
        sec = str(r["theme"])
        if sec_cnt.get(sec, 0) >= 3:
            continue
        picked.append(str(r["ticker"]))
        sec_cnt[sec] = sec_cnt.get(sec, 0) + 1
        if len(picked) >= top_n:
            break
    if len(picked) < 2:
        return {}
    sub_r = adj_stk[picked].pct_change().tail(90).fillna(0.0).to_numpy(dtype=float)
    cov = rmt_clean_cov(sub_r, downside_wt=0.75)
    mu_map = dict(zip(df["ticker"], df["score"]))
    mu = np.array([max(0.0, float(mu_map.get(tk, 0.0))) * 0.03 for tk in picked], dtype=float)
    w = eng.solve_long_only_mv(cov, mu=mu, gamma=4.5, max_w=min(0.15, 1.5 / len(picked)))
    return {tk: float(wt) for tk, wt in zip(picked, w) if wt > 0.01}


def build_bucket_weights(
    etf_adj: pd.DataFrame,
    adj_stk: pd.DataFrame,
    raw_stk: pd.DataFrame,
    fund_snap: Dict[str, dict],
    macro_st: Dict[str, float],
    theme_map: Dict[str, str],
    bucket_specs: List[Tuple[str, List[str], float]],  # (bucket_name, tickers_or_SPECIAL, base_risk_budget)
    method: str = "bucket_erc",
    min_trend: float = 0.0,
    rate_carry_floor: float = 0.0,
    use_kalman: bool = True,
    max_bucket_w: float = 0.65,
) -> Dict[str, float]:
    """True Orthogonal Macro-Bucket Risk Parity / RMT-ERC / Trend-Tilted Allocator."""
    bond_bull = bool(macro_st["bond_bull"])
    cn10y_chg = float(macro_st.get("cn10y_chg63", 0.0))
    trend_fn = _combined_trend if use_kalman else multi_horizon_tsmom_signal

    # Step 1: Construct each orthogonal bucket's internal sub-portfolio & synthetic return series
    bucket_subw: Dict[str, Dict[str, float]] = {}
    bucket_rets: Dict[str, pd.Series] = {}
    bucket_budget: Dict[str, float] = {}

    for bname, members, base_b in bucket_specs:
        if bname == "CN_PIT_STOCKS":
            # Only allocate to A-share stocks when market or macro is not in freefall
            bs = etf_adj["510300.SH"].dropna() if "510300.SH" in etf_adj.columns else pd.Series(dtype=float)
            btrend = trend_fn(bs) if len(bs) >= 65 else 0.0
            if btrend < -0.25 and macro_st["macro_equity_score"] < 0.45:
                continue
            sw = select_macro_adaptive_pit_stocks(adj_stk, raw_stk, etf_adj, fund_snap, macro_st, theme_map, top_n=12)
            if not sw:
                continue
            cols = [k for k in sw if k in adj_stk.columns]
            r_df = adj_stk[cols].pct_change().tail(90).fillna(0.0)
            wv = np.array([sw[k] for k in cols], dtype=float)
            bucket_subw[bname] = sw
            bucket_rets[bname] = pd.Series(r_df.to_numpy(dtype=float) @ wv, index=r_df.index)
            # Tilt budget smoothly by macro_equity_score + trend
            tilt = float(np.clip(0.55 + 0.45 * btrend + 0.30 * (macro_st["macro_equity_score"] - 0.5), 0.25, 1.35))
            bucket_budget[bname] = base_b * tilt
            continue

        # Standard ETF bucket
        cands = []
        for tk in members:
            if tk not in etf_adj.columns:
                continue
            if bname == "RATES" and not bond_bull:
                continue
            s = etf_adj[tk].dropna()
            if len(s) < 65:
                continue
            tr = trend_fn(s)
            # Rates bucket has positive structural carry in China: allow gently lower trend threshold
            thresh = (-0.15 if (bname == "RATES" and cn10y_chg <= 0.15) else min_trend)
            if tr > thresh:
                cands.append((tk, tr, s))
        if not cands:
            continue

        # Internal weighting within bucket: inverse-vol tilted by trend strength (pick top 2 in equity/qdii buckets)
        cands.sort(key=lambda x: x[1], reverse=True)
        if bname in ("GLOBAL_QDII", "CN_EQUITY", "COMMODITY") and len(cands) > 2:
            cands = cands[:2]
        iv = {}
        for tk, tr, s in cands:
            v = float(s.pct_change().tail(60).std() * math.sqrt(252.0))
            iv[tk] = (max(0.20, 0.55 + 0.65 * tr)) / max(v if math.isfinite(v) else 0.15, 0.025)
        tot_iv = sum(iv.values())
        sw = {tk: val / tot_iv for tk, val in iv.items()}
        cols = list(sw.keys())
        r_df = etf_adj[cols].pct_change().tail(90).fillna(0.0)
        wv = np.array([sw[k] for k in cols], dtype=float)
        bucket_subw[bname] = sw
        bucket_rets[bname] = pd.Series(r_df.to_numpy(dtype=float) @ wv, index=r_df.index)
        avg_tr = sum(sw[tk] * tr for tk, tr, _ in cands)
        # Trend-tilted risk budget (keeps minimum diversification while rewarding strong trends!)
        tilt = float(np.clip(0.65 + 0.55 * avg_tr, 0.30, 1.35))
        if bname == "RATES" and cn10y_chg < -0.05:
            tilt *= 1.15  # rate-cutting tailwind boosts bond risk budget
        bucket_budget[bname] = base_b * tilt

    if not bucket_rets:
        return {SAFE: 0.98}

    # Step 2: Solve Cross-Bucket Weights using RMT-Denoised Asymmetric Covariance!
    bnames = list(bucket_rets.keys())
    if len(bnames) == 1:
        bw = np.array([1.0])
    else:
        rmat_df = pd.DataFrame({b: bucket_rets[b] for b in bnames}).dropna(how="all").fillna(0.0)
        cov_b = rmt_clean_cov(rmat_df.to_numpy(dtype=float), downside_wt=0.70)
        budgets = np.array([bucket_budget[b] for b in bnames], dtype=float)
        if method == "bucket_hrp":
            bw = solve_hrp_weights(cov_b)
            # Gentle blend with risk budgets
            bw = 0.65 * bw + 0.35 * solve_erc_weights(cov_b, budgets=budgets, max_w=max_bucket_w)
            bw = bw / bw.sum()
        elif method == "bucket_erc":
            bw = solve_erc_weights(cov_b, budgets=budgets, max_w=max_bucket_w)
        else:
            # RMT Black-Litterman Tangency across orthogonal buckets
            vols_b = np.sqrt(np.maximum(np.diag(cov_b), 1e-6))
            mu_b = (budgets / budgets.mean()) * 0.65 * vols_b  # implied Sharpe proportional to budget tilt
            bw = eng.solve_long_only_mv(cov_b, mu=mu_b, gamma=4.0, max_w=max_bucket_w)

    # Expand bucket weights into asset weights
    raw: Dict[str, float] = {}
    for b, w_b in zip(bnames, bw):
        for tk, w_a in bucket_subw[b].items():
            raw[tk] = raw.get(tk, 0.0) + float(w_b) * float(w_a) * 0.98

    # Optional structural rate carry floor (China Bonds when bond_bull=True)
    if rate_carry_floor > 0 and bond_bull:
        bond_w = sum(raw.get(b, 0.0) for b in ("511010.SH", "511260.SH", "511090.SH"))
        if bond_w < rate_carry_floor:
            need = rate_carry_floor - bond_w
            scale = (0.98 - need) / max(sum(raw.values()), 1e-6)
            raw = {k: v * scale for k, v in raw.items()}
            pref_b = "511260.SH" if "511260.SH" in etf_adj.columns and len(etf_adj["511260.SH"].dropna()) >= 65 else "511010.SH"
            raw[pref_b] = raw.get(pref_b, 0.0) + need

    return eng._enforce_caps_and_prune(raw, theme_map)


def run_backtest(
    label: str,
    adj_stk: pd.DataFrame,
    raw_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_by_tk: Dict[str, pd.DataFrame],
    macro: dict,
    theme_map: Dict[str, str],
    bt_dates: List[str],
    bucket_specs: List[Tuple[str, List[str], float]],
    method: str = "bucket_erc",
    min_trend: float = 0.0,
    rate_carry_floor: float = 0.0,
    use_kalman: bool = True,
    max_bucket_w: float = 0.65,
    deadband: float = 0.03,
    cost_bps_oneway: float = 20.0,
) -> dict:
    all_px = pd.concat([adj_stk, etf_adj], axis=1).sort_index()
    all_px = all_px.loc[:, ~all_px.columns.duplicated()]
    nav = 500000.0
    weights: Dict[str, float] = {}
    pending: Optional[Dict[str, float]] = None
    daily_rets: List[Tuple[str, float]] = []
    tot_to = 0.0

    for i, d in enumerate(bt_dates):
        if pending is not None:
            # Apply turnover deadband to cut churn
            new_w = {}
            for tk in set(weights) | set(pending):
                pw = pending.get(tk, 0.0)
                cw = weights.get(tk, 0.0)
                if pw == 0.0 or cw == 0.0 or abs(pw - cw) >= deadband:
                    if pw > 0:
                        new_w[tk] = pw
                else:
                    new_w[tk] = cw
            s_w = sum(new_w.values())
            if s_w > 0.98:
                new_w = {k: v * (0.98 / s_w) for k, v in new_w.items()}
            to = sum(abs(new_w.get(k, 0.0) - weights.get(k, 0.0)) for k in set(weights) | set(new_w))
            tot_to += to
            nav *= max(0.0, 1.0 - (to * 0.5) * (cost_bps_oneway * 2.0 / 10000.0))
            weights = new_w
            pending = None

        if i > 0 and weights:
            prev_d = bt_dates[i - 1]
            pr = 0.0
            for tk, w in weights.items():
                if tk in all_px.columns:
                    p0 = all_px.loc[prev_d, tk]
                    p1 = all_px.loc[d, tk]
                    if pd.notna(p0) and pd.notna(p1) and float(p0) > 0:
                        pr += w * (float(p1) / float(p0) - 1.0)
            pr += max(0.0, 1.0 - sum(weights.values())) * (RF_ANN / 252.0)
            nav *= (1.0 + pr)
            daily_rets.append((d, pr))
        elif i > 0:
            daily_rets.append((d, 0.0))

        if i == 0 or cal.is_month_end_session(d):
            fsnap = get_pit_fundamental_snapshot(fund_by_tk, d)
            mst = get_macro_regime_score(macro, d)
            pending = build_bucket_weights(
                etf_adj.loc[:d], adj_stk.loc[:d], raw_stk.loc[:d], fsnap, mst, theme_map,
                bucket_specs=bucket_specs, method=method, min_trend=min_trend,
                rate_carry_floor=rate_carry_floor, use_kalman=use_kalman, max_bucket_w=max_bucket_w,
            )

    def _stats(r_slice: List[float]):
        if len(r_slice) < 20:
            return 0.0, 0.0, 0.0, 0.0, 0.0
        a = np.asarray(r_slice, dtype=float)
        eq = np.cumprod(1.0 + a)
        tot = float(eq[-1] - 1.0)
        yrs = len(a) / 242.0
        cagr = float(eq[-1] ** (1.0 / yrs) - 1.0)
        sd = float(a.std())
        sh = float(((a.mean() - RF_ANN / 252.0) / sd) * math.sqrt(252.0)) if sd > 1e-9 else 0.0
        down = np.minimum(a - RF_ANN / 252.0, 0.0)
        dd_sd = float(np.sqrt(np.mean(down ** 2)))
        sortino = float(((a.mean() - RF_ANN / 252.0) / dd_sd) * math.sqrt(252.0)) if dd_sd > 1e-9 else 0.0
        mdd = float((eq / np.maximum.accumulate(eq) - 1.0).min())
        return tot * 100.0, cagr * 100.0, sh, sortino, mdd * 100.0

    all_r = [r for _, r in daily_rets]
    h1_r = [r for d, r in daily_rets if d <= "2021-12-31"]
    h2_r = [r for d, r in daily_rets if d >= "2022-01-01"]
    ytd_r = [r for d, r in daily_rets if d >= "2026-01-01"]
    # Positive calendar years
    by_y: Dict[str, List[float]] = {}
    for d, r in daily_rets:
        by_y.setdefault(d[:4], []).append(r)
    pos_y = sum(1 for y, rs in by_y.items() if len(rs) >= 20 and np.prod(1.0 + np.asarray(rs)) > 1.0)
    tot_y = sum(1 for y, rs in by_y.items() if len(rs) >= 20)

    ret_a, cagr_a, sh_a, sor_a, mdd_a = _stats(all_r)
    _, _, sh_1, _, mdd_1 = _stats(h1_r)
    _, _, sh_2, _, mdd_2 = _stats(h2_r)
    ret_26, _, _, _, _ = _stats(ytd_r)
    calmar = (cagr_a / abs(mdd_a)) if mdd_a < -0.1 else 0.0
    ann_to = tot_to / (len(bt_dates) / 242.0)

    print(
        f"{label:26s} | {ret_a:+6.1f}% | {cagr_a:+5.2f}% | {sh_a:6.3f} | {sor_a:6.3f} | "
        f"{mdd_a:+6.2f}% | {calmar:5.2f} | {sh_1:5.2f} | {sh_2:5.2f} | {ret_26:+6.2f}% | {pos_y}/{tot_y} | {ann_to:4.1f}"
    )
    return {"label": label, "ret": ret_a, "cagr": cagr_a, "sharpe": sh_a, "mdd": mdd_a, "sh_1": sh_1, "sh_2": sh_2}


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
    bt_dates = all_dates[200:]  # 9.2Y: 2017-10-09..2026-12-16

    DOM_ETF_BUCKETS = [
        ("RATES", ["511010.SH", "511260.SH", "511090.SH"], 0.30),
        ("GOLD", ["518880.SH"], 0.25),
        ("DIV_DEF", ["512890.SH", "510880.SH"], 0.20),
        ("CN_EQUITY", ["510300.SH", "510500.SH", "159915.SZ", "511380.SH"], 0.13),
        ("COMMODITY", ["159985.SZ", "159980.SZ", "159981.SZ"], 0.12),
    ]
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

    print(f"=== ROUND 2 BREAKTHROUGH ({bt_dates[0]}..{bt_dates[-1]}, 9.2Y, 20bps 1-way / 40bps RT, 1.0x) ===")
    print(f"{'Strategy':26s} | {'9.2Y':>7s} | {'CAGR':>6s} | {'Sharpe':>6s} | {'Sortin':>6s} | {'MaxDD':>7s} | {'Calm':>5s} | {'H1 Sh':>5s} | {'H2 Sh':>5s} | {'2026':>7s} | {'PosY':>5s} | {'TO/y':>4s}")
    print("-" * 126)

    # Track A: Pure Domestic China (0% QDII)
    run_backtest("A_DOM_B_ERC_ETF", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, DOM_ETF_BUCKETS, method="bucket_erc", min_trend=0.0, rate_carry_floor=0.25)
    run_backtest("A_DOM_B_HRP_ETF", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, DOM_ETF_BUCKETS, method="bucket_hrp", min_trend=0.0, rate_carry_floor=0.25)
    run_backtest("A_DOM_B_ERC_PIT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, DOM_HYBRID_BUCKETS, method="bucket_erc", min_trend=0.0, rate_carry_floor=0.25)
    run_backtest("A_DOM_B_BL_PIT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, DOM_HYBRID_BUCKETS, method="bucket_bl", min_trend=0.0, rate_carry_floor=0.20)

    # Track B: A-Share Account Global All-Weather (100% RMB 场内交易!)
    run_backtest("A_GLB_B_ERC_ETF", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_ETF_BUCKETS, method="bucket_erc", min_trend=0.0, rate_carry_floor=0.25)
    run_backtest("A_GLB_B_HRP_ETF", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_ETF_BUCKETS, method="bucket_hrp", min_trend=0.0, rate_carry_floor=0.25)
    run_backtest("A_GLB_B_BL_ETF", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_ETF_BUCKETS, method="bucket_bl", min_trend=0.0, rate_carry_floor=0.20)
    run_backtest("A_GLB_B_ERC_PIT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_HYBRID_BUCKETS, method="bucket_erc", min_trend=0.0, rate_carry_floor=0.25)
    run_backtest("A_GLB_B_HRP_PIT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_HYBRID_BUCKETS, method="bucket_hrp", min_trend=0.0, rate_carry_floor=0.25)
    run_backtest("A_GLB_B_BL_PIT", adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates, GLOBAL_HYBRID_BUCKETS, method="bucket_bl", min_trend=0.0, rate_carry_floor=0.20)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
