#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 1-2 Quantitative Alpha Research Lab: Searching for Genuine Sharpe > 1.20 A-Share Strategies.

Strictly causal, 1.0x zero leverage, 20bps one-way cost (40bps round-trip), T+1 rebalance,
evaluated over 9.2 years (2017-10-09..2026-12-16, 2,231 sessions) with Half-1 (2017-2021) vs
Half-2 (2022-2026) Out-of-Sample stability checks!

Explores BOTH:
  - Track A (Pure Domestic A-Share, 0% QDII): PIT Fundamentals + China Macro + RMT/HRP/ERC + Bonds/Gold/Div/Comm
  - Track B (A-Share Account Global All-Weather, 100% RMB场内可买): Adds A-share-listed QDII ETFs (513500/513100/513030/513520)
"""
from __future__ import annotations

import json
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

RF_ANN = 0.018
SAFE = au.SAFE_CASH_ETF


# ============================================================================
# Advanced Mathematical Primitives (Pure NumPy, Zero sklearn/scipy)
# ============================================================================
def rmt_clean_cov(rets: np.ndarray, downside_wt: float = 0.65) -> np.ndarray:
    """Marchenko-Pastur Random Matrix Theory (RMT) eigenvalue-denoised asymmetric covariance."""
    T, N = rets.shape
    if T < 20 or N <= 1:
        return np.eye(max(N, 1)) * 0.04
    X = np.nan_to_num(rets, nan=0.0)
    Xc = X - X.mean(axis=0, keepdims=True)
    full_c = (Xc.T @ Xc) / max(T - 1, 1)
    neg = np.minimum(Xc, 0.0)
    down_c = (neg.T @ neg) / max(T - 1, 1) * 2.0
    C = downside_wt * down_c + (1.0 - downside_wt) * full_c

    vols = np.sqrt(np.maximum(np.diag(C), 1e-10))
    corr = C / np.outer(vols, vols)
    corr = np.clip(0.5 * (corr + corr.T), -0.999, 0.999)
    np.fill_diagonal(corr, 1.0)

    eigvals, eigvecs = np.linalg.eigh(corr)
    q = N / float(T)
    lam_plus = (1.0 + math.sqrt(q)) ** 2
    noise_mask = eigvals <= lam_plus
    if np.any(noise_mask) and not np.all(noise_mask):
        noise_avg = float(eigvals[noise_mask].mean())
        eigvals_clean = np.where(noise_mask, max(noise_avg, 1e-4), eigvals)
    else:
        eigvals_clean = np.maximum(eigvals, 1e-4)
    corr_clean = (eigvecs * eigvals_clean) @ eigvecs.T
    d_fix = np.sqrt(np.maximum(np.diag(corr_clean), 1e-10))
    corr_clean = corr_clean / np.outer(d_fix, d_fix)
    cov_clean = corr_clean * np.outer(vols, vols) * 252.0
    return 0.5 * (cov_clean + cov_clean.T)


def solve_erc_weights(cov: np.ndarray, budgets: Optional[np.ndarray] = None, max_w: float = 0.45) -> np.ndarray:
    """Spinu (2013) / Cyclical Coordinate Descent Equal Risk Contribution (Risk Parity) solver.

    Finds w > 0 such that w_i * (Cov @ w)_i / (w^T Cov w) = b_i (risk budget).
    """
    n = cov.shape[0]
    if n == 0:
        return np.array([], dtype=float)
    if n == 1:
        return np.array([1.0], dtype=float)
    C = 0.5 * (cov + cov.T) + np.eye(n) * 1e-6
    b = np.full(n, 1.0 / n) if budgets is None else np.asarray(budgets, dtype=float)
    b = b / b.sum()
    w = 1.0 / np.sqrt(np.maximum(np.diag(C), 1e-6))
    w = w / w.sum()
    for _ in range(80):
        for i in range(n):
            rc = float(C[i] @ w) - C[i, i] * w[i]
            disc = rc * rc + 4.0 * C[i, i] * b[i]
            w[i] = max(1e-6, (-rc + math.sqrt(max(disc, 1e-12))) / (2.0 * C[i, i]))
        w = w / w.sum()
    # Apply upper cap gently if needed
    for _ in range(10):
        over = w > max_w
        if not np.any(over):
            break
        excess = float((w[over] - max_w).sum())
        w[over] = max_w
        under = ~over
        if np.any(under) and w[under].sum() > 0:
            w[under] += excess * (w[under] / w[under].sum())
    return w / w.sum()


def solve_hrp_weights(cov: np.ndarray) -> np.ndarray:
    """López de Prado (2016) Hierarchical Risk Parity (pure NumPy recursive bisection)."""
    n = cov.shape[0]
    if n <= 1:
        return np.ones(n, dtype=float)
    vols = np.sqrt(np.maximum(np.diag(cov), 1e-10))
    corr = np.clip(cov / np.outer(vols, vols), -1.0, 1.0)
    dist = np.sqrt(np.maximum(0.0, 0.5 * (1.0 - corr)))
    # Simple greedy nearest-neighbor seriation (quasi-diagonalization)
    order = [int(np.argmin(vols))]
    rem = set(range(n)) - {order[0]}
    while rem:
        last = order[-1]
        nxt = min(rem, key=lambda j: dist[last, j])
        order.append(nxt)
        rem.remove(nxt)

    w = np.ones(n, dtype=float)
    clusters = [order]
    while clusters:
        nxt_clusters = []
        for cl in clusters:
            if len(cl) <= 1:
                continue
            mid = len(cl) // 2
            left, right = cl[:mid], cl[mid:]
            def _cl_var(idxs):
                sub = cov[np.ix_(idxs, idxs)]
                iv = 1.0 / np.maximum(np.diag(sub), 1e-8)
                iv /= iv.sum()
                return float(iv @ sub @ iv)
            vl, vr = _cl_var(left), _cl_var(right)
            alpha = 1.0 - vl / max(vl + vr, 1e-12)
            for i in left:
                w[i] *= alpha
            for i in right:
                w[i] *= (1.0 - alpha)
            if len(left) > 1:
                nxt_clusters.append(left)
            if len(right) > 1:
                nxt_clusters.append(right)
        clusters = nxt_clusters
    return w / w.sum()


def multi_horizon_tsmom_signal(s: pd.Series) -> float:
    """Continuous Vol-Normalized Multi-Horizon Sigmoid TSMOM (21d/63d/126d/252d) in [-1, +1]."""
    if len(s) < 65:
        return 0.0
    v60 = float(s.pct_change().tail(60).std() * math.sqrt(252.0))
    v = max(v60 if math.isfinite(v60) else 0.15, 0.03)
    comps = []
    for h, wt in ((21, 0.15), (63, 0.30), (126, 0.30), (252, 0.25)):
        if len(s) > h:
            r = float(s.iloc[-1] / s.iloc[-1 - h] - 1.0)
            z = r / (v * math.sqrt(h / 252.0))
            comps.append((wt, math.tanh(0.85 * z)))
    if not comps:
        return 0.0
    tot_w = sum(w for w, _ in comps)
    return sum(w * val for w, val in comps) / tot_w


# ============================================================================
# Point-in-Time Non-Price Data Loaders (Strictly Causal!)
# ============================================================================
def load_pit_fundamentals(path: Path) -> Dict[str, pd.DataFrame]:
    """Load quarterly PIT fundamentals grouped by ticker, sorted by notice_date."""
    df = pd.read_csv(path, dtype={"ticker": str, "notice_date": str, "report_date": str})
    for col in ("eps", "bps", "roe", "gross_margin", "rev_yoy", "np_yoy", "rev_qoq", "np_qoq", "ocf_ps", "div_yield"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.sort_values(["ticker", "notice_date", "report_date"])
    return {tk: g.reset_index(drop=True) for tk, g in df.groupby("ticker")}


def get_pit_fundamental_snapshot(fund_by_tk: Dict[str, pd.DataFrame], asof_date: str) -> Dict[str, dict]:
    """Strictly causal: return latest financial report with notice_date < asof_date per ticker."""
    snap: Dict[str, dict] = {}
    for tk, g in fund_by_tk.items():
        # Strictly strictly before asof_date (no same-day after-hours look-ahead)
        sub = g[g["notice_date"] < asof_date]
        if sub.empty:
            continue
        r = sub.iloc[-1]
        rep = str(r["report_date"])
        # Annualize cumulative quarterly EPS / ROE / OCF based on report month (Q1*4, Q2*2, Q3*4/3, Q4*1)
        mm = rep[5:7]
        ann_mult = {"03": 4.0, "06": 2.0, "09": 1.3333, "12": 1.0}.get(mm, 1.0)
        eps = float(r["eps"]) * ann_mult if pd.notna(r["eps"]) else np.nan
        roe = float(r["roe"]) * ann_mult if pd.notna(r["roe"]) else np.nan
        ocf = float(r["ocf_ps"]) * ann_mult if pd.notna(r["ocf_ps"]) else np.nan
        # Cash-flow quality: OCF/EPS ratio (clipped)
        cf_qual = (ocf / max(abs(eps), 0.15)) if (math.isfinite(ocf) and math.isfinite(eps) and eps > 0) else np.nan
        if math.isfinite(cf_qual):
            cf_qual = max(-1.0, min(3.0, cf_qual))
        snap[tk] = {
            "eps_ann": eps,
            "bps": float(r["bps"]) if pd.notna(r["bps"]) else np.nan,
            "roe_ann": roe,
            "gross_margin": float(r["gross_margin"]) if pd.notna(r["gross_margin"]) else np.nan,
            "np_yoy": float(r["np_yoy"]) if pd.notna(r["np_yoy"]) else np.nan,
            "np_qoq": float(r["np_qoq"]) if pd.notna(r["np_qoq"]) else np.nan,
            "rev_yoy": float(r["rev_yoy"]) if pd.notna(r["rev_yoy"]) else np.nan,
            "cf_qual": cf_qual,
            "div_yield": float(r["div_yield"]) if pd.notna(r["div_yield"]) else np.nan,
        }
    return snap


def load_macro_state_series(path: Path) -> dict:
    """Load 10Y China macro & yield curve with STRICT causal publication lag."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    yc = pd.DataFrame(raw["yield_curve"])
    yc["date"] = yc["date"].astype(str)
    for c in ("cn2y", "cn5y", "cn10y", "cn30y", "cn_slope_10_2", "us10y"):
        yc[c] = pd.to_numeric(yc[c], errors="coerce")
    yc = yc.set_index("date").sort_index().ffill()

    # Lag monthly macro series by +25 calendar days after report_date (strict causal disclosure)
    def _lag_df(rows, cols):
        df = pd.DataFrame(rows)
        df["pub_date"] = (pd.to_datetime(df["report_date"]) + pd.Timedelta(days=25)).dt.strftime("%Y-%m-%d")
        for c in cols:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df.set_index("pub_date")[cols].sort_index()

    money = _lag_df(raw["money"], ["m1", "m2"])
    money["m1_m2"] = money["m1"] - money["m2"]
    money["m1_m2_chg3"] = money["m1_m2"].diff(3)

    pmi = _lag_df(raw["pmi"], ["pmi_mfg", "pmi_nonmfg"])
    pmi["pmi_chg3"] = pmi["pmi_mfg"].diff(3)

    cpi = _lag_df(raw["cpi"], ["cpi_yoy"])
    ppi = _lag_df(raw["ppi"], ["ppi_yoy"])
    infl = cpi.join(ppi, how="outer").ffill()
    infl["cpi_ppi"] = infl["cpi_yoy"] - infl["ppi_yoy"]
    infl["cpi_ppi_chg3"] = infl["cpi_ppi"].diff(3)
    return {"yc": yc, "money": money, "pmi": pmi, "infl": infl}


def get_macro_regime_score(macro: dict, asof_date: str) -> Dict[str, float]:
    """Return strictly causal China Non-Price Macro State at asof_date."""
    out = {"cn10y_chg63": 0.0, "cn_slope": 0.4, "m1_m2_chg3": 0.0, "pmi_mfg": 50.0, "cpi_ppi_chg3": 0.0, "macro_equity_score": 0.5, "bond_bull": True}
    yc = macro["yc"].loc[:asof_date]
    if len(yc) >= 65 and pd.notna(yc["cn10y"].iloc[-1]) and pd.notna(yc["cn10y"].iloc[-64]):
        out["cn10y_chg63"] = float(yc["cn10y"].iloc[-1] - yc["cn10y"].iloc[-64])
        out["bond_bull"] = out["cn10y_chg63"] <= 0.25  # bond bear only if 10Y yield surges > +25bps in 3m
    if len(yc) >= 1 and pd.notna(yc["cn_slope_10_2"].iloc[-1]):
        out["cn_slope"] = float(yc["cn_slope_10_2"].iloc[-1])

    m = macro["money"].loc[:asof_date]
    if not m.empty and pd.notna(m["m1_m2_chg3"].iloc[-1]):
        out["m1_m2_chg3"] = float(m["m1_m2_chg3"].iloc[-1])
    p = macro["pmi"].loc[:asof_date]
    if not p.empty and pd.notna(p["pmi_mfg"].iloc[-1]):
        out["pmi_mfg"] = float(p["pmi_mfg"].iloc[-1])
    inf = macro["infl"].loc[:asof_date]
    if not inf.empty and pd.notna(inf["cpi_ppi_chg3"].iloc[-1]):
        out["cpi_ppi_chg3"] = float(inf["cpi_ppi_chg3"].iloc[-1])

    # Composite China Macro Equity Friendliness [0..1] (strictly non-price!)
    s = 0.50
    s += 0.15 * math.tanh(out["m1_m2_chg3"] / 2.0)       # rising M1-M2 = corporate cash activation
    s += 0.15 * math.tanh((out["pmi_mfg"] - 49.8) / 1.5) # PMI expansion
    s += 0.10 * math.tanh(-out["cn10y_chg63"] / 0.25)    # falling rates / monetary easing
    s += 0.10 * math.tanh(out["cpi_ppi_chg3"] / 2.0)     # downstream margin expansion
    out["macro_equity_score"] = float(np.clip(s, 0.05, 0.95))
    return out


# ============================================================================
# Non-Price Fundamental + Technical Stock Alpha Selector
# ============================================================================
def select_pit_fundamental_stocks(
    adj_stk: pd.DataFrame,
    raw_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_snap: Dict[str, dict],
    theme_map: Dict[str, str],
    top_n: int = 12,
    use_rmt: bool = True,
    pure_fund_weight: float = 0.55,
) -> Dict[str, float]:
    """Select A-share leaders combining PIT Non-Price Fundamentals (ROE/OCF/GM/SUE/Value) + Low-IVOL/Clenow."""
    if adj_stk.empty or len(adj_stk) < 90:
        return {SAFE: 1.0}
    rets = adj_stk.pct_change()
    b_ret = etf_adj["510300.SH"].pct_change().reindex(rets.index).fillna(0.0) if "510300.SH" in etf_adj.columns else pd.Series(0.0, index=rets.index)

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
        if r20 > 0.40:  # anti-blowoff
            continue
        sma120 = float(s.tail(min(120, len(s))).mean())
        if last_adj < sma120 * 0.92:  # avoid falling knives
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
        mom_adj = (0.55 * r63 + 0.45 * r126) / max(vol60, 0.12)
        clenow = eng._clenow_r2_slope(s.tail(90).to_numpy(dtype=float))

        # Non-price PIT fundamentals
        fs = fund_snap.get(tk) or {}
        roe = fs.get("roe_ann", np.nan)
        gm = fs.get("gross_margin", np.nan)
        np_yoy = fs.get("np_yoy", np.nan)
        np_qoq = fs.get("np_qoq", np.nan)
        cf_q = fs.get("cf_qual", np.nan)
        eps = fs.get("eps_ann", np.nan)
        bps = fs.get("bps", np.nan)
        ep = (eps / last_raw) if (math.isfinite(eps) and last_raw > 0) else np.nan
        bp = (bps / last_raw) if (math.isfinite(bps) and last_raw > 0) else np.nan

        rows.append({
            "ticker": tk, "theme": theme_map.get(tk, "其他行业"),
            "roe": roe, "gm": gm, "np_yoy": np_yoy, "np_qoq": np_qoq,
            "cf_q": cf_q, "ep": ep, "bp": bp,
            "mom_adj": mom_adj, "clenow": clenow, "neg_idio": -idio_vol,
        })

    if len(rows) < 4:
        return {SAFE: 1.0}
    df = pd.DataFrame(rows)

    def _z(col: pd.Series) -> pd.Series:
        valid = col.dropna()
        if len(valid) < 5 or float(valid.std()) < 1e-9:
            return pd.Series(0.0, index=col.index)
        med = float(valid.median())
        filled = col.fillna(med)
        return ((filled - float(filled.mean())) / max(float(filled.std()), 1e-9)).clip(-3.0, 3.0)

    # Non-Price Fundamental Composite (Profitability + Cash Quality + Earnings Accel + Value)
    fund_score = (
        0.30 * _z(df["roe"])
        + 0.15 * _z(df["gm"])
        + 0.20 * _z(df["cf_q"])
        + 0.15 * _z(df["np_yoy"].clip(-80, 200))
        + 0.10 * _z(df["np_qoq"].clip(-80, 200))
        + 0.10 * (0.6 * _z(df["ep"].clip(-0.2, 0.3)) + 0.4 * _z(df["bp"].clip(0, 3.0)))
    )
    tech_score = 0.35 * _z(df["mom_adj"]) + 0.30 * _z(df["clenow"]) + 0.35 * _z(df["neg_idio"])
    df["score"] = pure_fund_weight * fund_score + (1.0 - pure_fund_weight) * tech_score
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
        return {picked[0]: 1.0} if picked else {SAFE: 1.0}

    sub_r = adj_stk[picked].pct_change().tail(90).fillna(0.0).to_numpy(dtype=float)
    cov = rmt_clean_cov(sub_r, downside_wt=0.75) if use_rmt else eng._semicov(sub_r, downside_wt=0.80)
    mu_map = dict(zip(df["ticker"], df["score"]))
    mu = np.array([max(0.0, float(mu_map.get(tk, 0.0))) * 0.035 for tk in picked], dtype=float)
    w = eng.solve_long_only_mv(cov, mu=mu, gamma=4.0, max_w=min(0.16, 1.6 / len(picked)))
    return {tk: float(wt) for tk, wt in zip(picked, w) if wt > 0.01}


# ============================================================================
# Strategy Builders (Track A Domestic Only vs Track B A-Share Global All-Weather)
# ============================================================================
DOMESTIC_BONDS = ["511010.SH", "511260.SH", "511090.SH"]
DOMESTIC_HAVENS = ["518880.SH", "511010.SH", "511260.SH", "511090.SH", "512890.SH", "510880.SH", "159985.SZ", "159980.SZ", "159981.SZ", "511380.SH"]
GLOBAL_QDII = ["513500.SH", "513100.SH", "513030.SH", "513520.SH"]


def build_candidate_weights(
    name: str,
    adj_stk: pd.DataFrame,
    raw_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_snap: Dict[str, dict],
    macro_st: Dict[str, float],
    theme_map: Dict[str, str],
) -> Dict[str, float]:
    bond_bull = bool(macro_st["bond_bull"])
    m_eq = float(macro_st["macro_equity_score"])
    is_bull = True
    if "510300.SH" in etf_adj.columns:
        bs = etf_adj["510300.SH"].dropna()
        if len(bs) >= 200:
            is_bull = float(bs.iloc[-1]) >= float(bs.tail(200).mean()) * 0.985

    def _safe_bond() -> str:
        for b in ("511260.SH", "511010.SH"):
            if bond_bull and b in etf_adj.columns and len(etf_adj[b].dropna()) >= 65:
                s = etf_adj[b].dropna()
                if float(s.iloc[-1]) >= float(s.tail(min(120, len(s))).mean()) * 0.995:
                    return b
        return SAFE

    def _active_etf_sleeve(pool: List[str], method: str = "erc", min_sig: float = 0.05) -> Dict[str, float]:
        passing = []
        sigs = {}
        for tk in pool:
            if tk not in etf_adj.columns:
                continue
            if tk in DOMESTIC_BONDS and not bond_bull:
                continue
            s = etf_adj[tk].dropna()
            if len(s) < 65:
                continue
            sig = multi_horizon_tsmom_signal(s)
            if sig > min_sig:
                passing.append(tk)
                sigs[tk] = sig
        if not passing:
            return {_safe_bond(): 1.0}
        if len(passing) == 1:
            return {passing[0]: 1.0}
        r_mat = etf_adj[passing].pct_change().tail(90).fillna(0.0).to_numpy(dtype=float)
        cov = rmt_clean_cov(r_mat, downside_wt=0.65)
        if method == "hrp":
            w = solve_hrp_weights(cov)
        elif method == "erc_tilt":
            b = np.array([max(0.15, sigs[tk]) for tk in passing], dtype=float)
            w = solve_erc_weights(cov, budgets=b, max_w=0.40)
        elif method == "tangency":
            mu = np.array([sigs[tk] * 0.08 for tk in passing], dtype=float)
            w = eng.solve_long_only_mv(cov, mu=mu, gamma=4.5, max_w=0.38)
        else:
            w = solve_erc_weights(cov, max_w=0.40)
        return {tk: float(wt) for tk, wt in zip(passing, w) if wt > 0.01}

    def _vol_target_blend(w_risky: Dict[str, float], target_vol: float, all_px: pd.DataFrame) -> Dict[str, float]:
        """Scale risky sleeve <= 1.0x to target annualized vol, parking remainder in safe China bond/cash."""
        cols = [k for k in w_risky if k in all_px.columns]
        if not cols:
            return {_safe_bond(): 0.98}
        wv = np.array([w_risky[k] for k in cols], dtype=float)
        sub = all_px[cols].pct_change().tail(60).fillna(0.0).to_numpy(dtype=float)
        if len(sub) < 20:
            return {k: v * 0.98 for k, v in w_risky.items()}
        p_rets = sub @ wv
        pv = float(np.std(p_rets) * math.sqrt(252.0))
        scale = min(1.0, target_vol / max(pv, 0.02))
        out = {k: v * scale * 0.98 for k, v in w_risky.items()}
        rem = 0.98 * (1.0 - scale)
        if rem > 0.01:
            sb = _safe_bond()
            out[sb] = out.get(sb, 0.0) + rem
        return out

    all_px = pd.concat([adj_stk, etf_adj], axis=1)

    # --- TRACK A: PURE DOMESTIC A-SHARE ONLY (0% QDII) ---
    if name == "A_DOM_FUND_RMT":
        # Pure domestic: PIT Fundamental Quality A-Shares + Domestic Bonds/Gold/Div/Comm via RMT-ERC + Macro Tilt
        cta = _active_etf_sleeve(DOMESTIC_HAVENS, method="erc_tilt", min_sig=0.05)
        if not is_bull:
            raw = {k: v * 0.98 for k, v in cta.items()}
        else:
            eq = select_pit_fundamental_stocks(adj_stk, raw_stk, etf_adj, fund_snap, theme_map, top_n=12, use_rmt=True, pure_fund_weight=0.55)
            eq_share = float(np.clip(0.30 + 0.35 * m_eq, 0.30, 0.62))
            raw = {}
            for k, v in eq.items(): raw[k] = raw.get(k, 0.0) + eq_share * 0.98 * v
            for k, v in cta.items(): raw[k] = raw.get(k, 0.0) + (1.0 - eq_share) * 0.98 * v
        return eng._enforce_caps_and_prune(raw, theme_map)

    if name == "A_DOM_FUND_VT8":
        # Domestic PIT Fundamentals + Domestic Macro CTA + 8% Vol Targeting into China Bonds
        cta = _active_etf_sleeve(DOMESTIC_HAVENS, method="erc_tilt", min_sig=0.03)
        eq = select_pit_fundamental_stocks(adj_stk, raw_stk, etf_adj, fund_snap, theme_map, top_n=12, use_rmt=True, pure_fund_weight=0.60)
        eq_share = (0.25 + 0.35 * m_eq) if is_bull else 0.10
        risky = {}
        for k, v in eq.items(): risky[k] = risky.get(k, 0.0) + eq_share * v
        for k, v in cta.items(): risky[k] = risky.get(k, 0.0) + (1.0 - eq_share) * v
        raw = _vol_target_blend(risky, target_vol=0.075, all_px=all_px)
        return eng._enforce_caps_and_prune(raw, theme_map)

    if name == "A_DOM_HRP_MACRO":
        # Pure domestic Hierarchical Risk Parity across Equity Sleeve + Gold + 5Y/10Y/30Y Bonds + DivLowVol + Comm
        cta = _active_etf_sleeve(DOMESTIC_HAVENS, method="hrp", min_sig=0.02)
        eq = select_pit_fundamental_stocks(adj_stk, raw_stk, etf_adj, fund_snap, theme_map, top_n=14, use_rmt=True, pure_fund_weight=0.60)
        eq_w = 0.35 if (is_bull and m_eq >= 0.45) else (0.18 if is_bull else 0.0)
        risky = {}
        for k, v in eq.items(): risky[k] = risky.get(k, 0.0) + eq_w * v
        for k, v in cta.items(): risky[k] = risky.get(k, 0.0) + (1.0 - eq_w) * v
        raw = _vol_target_blend(risky, target_vol=0.065, all_px=all_px)
        return eng._enforce_caps_and_prune(raw, theme_map)

    if name == "A_DOM_PURE_ETF_ERC":
        # 100% Pure Domestic ETFs (ZERO single stocks = ZERO survivorship bias!)
        dom_etfs = ["510300.SH", "510500.SH", "159915.SZ", "510880.SH", "512890.SH", "518880.SH", "511010.SH", "511260.SH", "511090.SH", "159985.SZ", "159980.SZ", "511380.SH"]
        risky = _active_etf_sleeve(dom_etfs, method="erc_tilt", min_sig=0.05)
        raw = _vol_target_blend(risky, target_vol=0.065, all_px=all_px)
        return eng._enforce_caps_and_prune(raw, theme_map)

    # --- TRACK B: A-SHARE ACCOUNT ALL-WEATHER (100% RMB场内 ETF + PIT A-Share Leaders) ---
    if name == "A_ALLWEATHER_ERC_QDII":
        # Orthogonal 4-Sleeve Risk Parity: PIT A-Share Quality + China Bonds/Gold/Div/Comm + A-Share QDII Trend
        # All 100% tradable inside a standard A-share RMB account!
        global_cta = _active_etf_sleeve(DOMESTIC_HAVENS + GLOBAL_QDII, method="erc_tilt", min_sig=0.05)
        eq = select_pit_fundamental_stocks(adj_stk, raw_stk, etf_adj, fund_snap, theme_map, top_n=12, use_rmt=True, pure_fund_weight=0.55)
        eq_w = float(np.clip(0.18 + 0.28 * m_eq, 0.15, 0.45)) if is_bull else 0.0
        risky = {}
        for k, v in eq.items(): risky[k] = risky.get(k, 0.0) + eq_w * v
        for k, v in global_cta.items(): risky[k] = risky.get(k, 0.0) + (1.0 - eq_w) * v
        raw = _vol_target_blend(risky, target_vol=0.075, all_px=all_px)
        return eng._enforce_caps_and_prune(raw, theme_map)

    if name == "A_ALLWEATHER_RMT_TAN":
        # RMT-Denoised Tangency across PIT A-Shares + Global QDII + Gold + China Bonds + Commodities (8% VolTarget)
        global_cta = _active_etf_sleeve(DOMESTIC_HAVENS + GLOBAL_QDII, method="tangency", min_sig=0.05)
        eq = select_pit_fundamental_stocks(adj_stk, raw_stk, etf_adj, fund_snap, theme_map, top_n=12, use_rmt=True, pure_fund_weight=0.55)
        eq_w = float(np.clip(0.22 + 0.28 * m_eq, 0.20, 0.48)) if is_bull else 0.0
        risky = {}
        for k, v in eq.items(): risky[k] = risky.get(k, 0.0) + eq_w * v
        for k, v in global_cta.items(): risky[k] = risky.get(k, 0.0) + (1.0 - eq_w) * v
        raw = _vol_target_blend(risky, target_vol=0.085, all_px=all_px)
        return eng._enforce_caps_and_prune(raw, theme_map)

    if name == "A_GLOBAL_PURE_ETF_ERC":
        # 100% PURE ETF (ZERO single stocks = ZERO survivorship bias! 100% A-share RMB ETFs)
        pool = ["510300.SH", "510880.SH", "512890.SH", "518880.SH", "511010.SH", "511260.SH", "511090.SH",
                "159985.SZ", "159980.SZ", "511380.SH", "513500.SH", "513100.SH", "513030.SH", "513520.SH"]
        risky = _active_etf_sleeve(pool, method="erc_tilt", min_sig=0.05)
        raw = _vol_target_blend(risky, target_vol=0.075, all_px=all_px)
        return eng._enforce_caps_and_prune(raw, theme_map)

    if name == "A_GLOBAL_PURE_ETF_HRP":
        # 100% PURE ETF Hierarchical Risk Parity (ZERO single stocks = ZERO survivorship bias!)
        pool = ["510300.SH", "510880.SH", "512890.SH", "518880.SH", "511010.SH", "511260.SH", "511090.SH",
                "159985.SZ", "159980.SZ", "511380.SH", "513500.SH", "513100.SH", "513030.SH", "513520.SH"]
        risky = _active_etf_sleeve(pool, method="hrp", min_sig=0.04)
        raw = _vol_target_blend(risky, target_vol=0.070, all_px=all_px)
        return eng._enforce_caps_and_prune(raw, theme_map)

    return {SAFE: 0.98}


def evaluate_strategy(
    name: str,
    adj_stk: pd.DataFrame,
    raw_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_by_tk: Dict[str, pd.DataFrame],
    macro: dict,
    theme_map: Dict[str, str],
    bt_dates: List[str],
    cost_bps_oneway: float = 20.0,
) -> dict:
    all_px = pd.concat([adj_stk, etf_adj], axis=1).sort_index()
    all_px = all_px.loc[:, ~all_px.columns.duplicated()]
    nav = 500000.0
    weights: Dict[str, float] = {}
    pending: Optional[Dict[str, float]] = None
    nav_list: List[Tuple[str, float]] = []
    daily_rets: List[Tuple[str, float]] = []
    tot_turnover = 0.0

    for i, d in enumerate(bt_dates):
        if pending is not None:
            to = sum(abs(pending.get(k, 0.0) - weights.get(k, 0.0)) for k in set(weights) | set(pending))
            tot_turnover += to
            nav *= max(0.0, 1.0 - (to * 0.5) * (cost_bps_oneway * 2.0 / 10000.0))
            weights = dict(pending)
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
        nav_list.append((d, nav))

        if i == 0 or cal.is_month_end_session(d):
            fsnap = get_pit_fundamental_snapshot(fund_by_tk, d)
            mst = get_macro_regime_score(macro, d)
            pending = build_candidate_weights(name, adj_stk.loc[:d], raw_stk.loc[:d], etf_adj.loc[:d], fsnap, mst, theme_map)

    def _stats(r_slice: List[float]) -> Tuple[float, float, float, float]:
        if len(r_slice) < 20:
            return 0.0, 0.0, 0.0, 0.0
        a = np.asarray(r_slice, dtype=float)
        eq = np.cumprod(1.0 + a)
        tot = float(eq[-1] - 1.0)
        yrs = len(a) / 242.0
        cagr = float(eq[-1] ** (1.0 / yrs) - 1.0)
        sd = float(a.std())
        sh = float(((a.mean() - RF_ANN / 252.0) / sd) * math.sqrt(252.0)) if sd > 1e-9 else 0.0
        mdd = float((eq / np.maximum.accumulate(eq) - 1.0).min())
        return tot * 100.0, cagr * 100.0, sh, mdd * 100.0

    all_r = [r for _, r in daily_rets]
    h1_r = [r for d, r in daily_rets if d <= "2021-12-31"]
    h2_r = [r for d, r in daily_rets if d >= "2022-01-01"]
    ytd_r = [r for d, r in daily_rets if d >= "2026-01-01"]

    ret_all, cagr_all, sh_all, mdd_all = _stats(all_r)
    _, _, sh_h1, mdd_h1 = _stats(h1_r)
    _, _, sh_h2, mdd_h2 = _stats(h2_r)
    ret_26, _, sh_26, mdd_26 = _stats(ytd_r)

    calmar = (cagr_all / abs(mdd_all)) if mdd_all < -0.1 else 0.0
    ann_to = tot_turnover / (len(bt_dates) / 242.0)
    return {
        "name": name, "ret": ret_all, "cagr": cagr_all, "sharpe": sh_all, "mdd": mdd_all, "calmar": calmar,
        "sh_h1": sh_h1, "sh_h2": sh_h2, "mdd_h2": mdd_h2, "ret_26": ret_26, "ann_to": ann_to,
    }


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

    candidates = [
        "A_DOM_FUND_RMT",
        "A_DOM_FUND_VT8",
        "A_DOM_HRP_MACRO",
        "A_DOM_PURE_ETF_ERC",
        "A_ALLWEATHER_ERC_QDII",
        "A_ALLWEATHER_RMT_TAN",
        "A_GLOBAL_PURE_ETF_ERC",
        "A_GLOBAL_PURE_ETF_HRP",
    ]
    print(f"=== 9.2Y STRICT CAUSAL RESEARCH ({bt_dates[0]}..{bt_dates[-1]}, {len(bt_dates)} sessions, 20bps 1-way) ===")
    print(f"{'Strategy':23s} | {'9.2Y Ret':>8s} | {'CAGR':>6s} | {'Sharpe':>6s} | {'MaxDD':>7s} | {'Calmar':>6s} | {'H1 Sh':>6s} | {'H2 Sh':>6s} | {'2026':>7s} | {'TO/yr':>5s}")
    print("-" * 114)
    results = []
    for c in candidates:
        r = evaluate_strategy(c, adj_stk, raw_stk, etf_adj, fund_by_tk, macro, theme_map, bt_dates)
        results.append(r)
        print(
            f"{r['name']:23s} | {r['ret']:+7.1f}% | {r['cagr']:+5.2f}% | {r['sharpe']:6.3f} | {r['mdd']:+6.2f}% | "
            f"{r['calmar']:6.3f} | {r['sh_h1']:6.3f} | {r['sh_h2']:6.3f} | {r['ret_26']:+6.2f}% | {r['ann_to']:5.1f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
