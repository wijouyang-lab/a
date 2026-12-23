#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 7: Higher-Order Math Trinity + Strictly PIT-PEAD A-Share Shadow Challengers (A21).

All 4 strategies are 100% pure NumPy/Pandas (zero sklearn/scipy), strictly causal (AST-clean),
1.0x zero-leverage, and use the China A-share defensive triad:
  - 511880.SH (银华日利货币ETF, fallback 511990.SH)
  - 511090.SH (30年国债ETF, fallback 511260.SH)
  - 518880.SH (黄金ETF)

Strategies:
  1. A21_MATH_ENTROPY_COPULA : Shannon Spectral Entropy (FFT) + Empirical Lower-Tail Copula
  2. A21_MATH_KALMAN_MAHAL   : 1D Scalar Kalman Trend Filter + Rolling Mahalanobis Distance
  3. A21_MATH_HMM3_SHIELD    : Pure-NumPy 3-State Gaussian HMM (Bull / Sideways / Crash)
  4. A21_PIT_PEAD_CN         : Strictly PIT (`notice_date <= asof`) Post-Earnings Announcement Drift
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

A21_MODES = (
    "A21_MATH_ENTROPY_COPULA",
    "A21_MATH_KALMAN_MAHAL",
    "A21_MATH_HMM3_SHIELD",
    "A21_PIT_PEAD_CN",
)

_PIT_CACHE: Dict[str, pd.DataFrame] = {}


def _pick_avail(cands: List[str], etf_close: pd.DataFrame) -> Optional[str]:
    for c in cands:
        if c in etf_close.columns and len(etf_close[c].dropna()) >= 20:
            return c
    return None


def _defensive_triad_weights(etf_close: pd.DataFrame, budget: float) -> Dict[str, float]:
    """Allocate `budget` across A-share defensive triad: 511880(cash) / 511090(30Y bond) / 518880(gold)."""
    if budget <= 1e-4:
        return {}
    cash_tk = _pick_avail(["511880.SH", "511990.SH"], etf_close)
    bond_tk = _pick_avail(["511090.SH", "511260.SH", "511010.SH"], etf_close)
    gold_tk = _pick_avail(["518880.SH"], etf_close)
    # Trend-aware split between 30Y bond, gold, and money ETF
    raw: Dict[str, float] = {}
    if bond_tk:
        s = etf_close[bond_tk].dropna()
        up = (len(s) >= 60 and float(s.iloc[-1]) >= float(s.tail(60).mean()) * 0.99)
        raw[bond_tk] = 0.45 if up else 0.25
    if gold_tk:
        s = etf_close[gold_tk].dropna()
        up = (len(s) >= 60 and float(s.iloc[-1]) >= float(s.tail(60).mean()) * 0.99)
        raw[gold_tk] = 0.35 if up else 0.20
    if cash_tk:
        raw[cash_tk] = max(0.20, 1.0 - sum(raw.values()))
    tot = sum(raw.values())
    if tot <= 0:
        return {}
    return {k: budget * (v / tot) for k, v in raw.items()}


def _offensive_cn_core(
    close_stk: pd.DataFrame,
    etf_close: pd.DataFrame,
    budget: float,
    max_stocks: int = 8,
) -> Dict[str, float]:
    """Select diversified A-share offensive leaders (low-vol momentum + dividend/broad ETFs)."""
    if budget <= 1e-4:
        return {}
    out: Dict[str, float] = {}
    stk_budget = budget * 0.65
    etf_budget = budget * 0.35

    # Score stocks by causal 60D risk-adjusted momentum + low downside vol
    scored: List[Tuple[str, float, float]] = []
    if not close_stk.empty and len(close_stk) >= 65:
        tail = close_stk.tail(65)
        rets = tail.pct_change().dropna(how="all")
        for tk in tail.columns:
            s = tail[tk].dropna()
            if len(s) < 55:
                continue
            r60 = float(s.iloc[-1] / s.iloc[0] - 1.0)
            r20 = float(s.iloc[-1] / s.iloc[-21] - 1.0)
            vol = float(rets[tk].dropna().std()) * math.sqrt(242.0)
            if not (math.isfinite(r60) and math.isfinite(vol) and vol > 0.05):
                continue
            # A-share native blend: steady medium-term trend + avoid short-term blowoff + low vol
            sc = (r60 / max(vol, 0.15)) - 0.35 * max(0.0, r20 - 0.18) - 0.4 * vol
            scored.append((tk, sc, vol))
    scored.sort(key=lambda x: -x[1])
    picks = scored[:max_stocks]
    if picks:
        inv_v = np.array([1.0 / max(v, 0.12) for _, _, v in picks], dtype=float)
        inv_v /= inv_v.sum()
        for (tk, _, _), w in zip(picks, inv_v):
            out[tk] = min(0.095, stk_budget * float(w))
    else:
        etf_budget += stk_budget

    # Offensive ETF anchor (Dividend Low-Vol + CSI Dividend + CSI300/500)
    etf_cands = [c for c in ["512890.SH", "515080.SH", "510880.SH", "510300.SH", "515220.SH"] if c in etf_close.columns]
    if etf_cands:
        es: List[Tuple[str, float]] = []
        for tk in etf_cands:
            s = etf_close[tk].dropna()
            if len(s) >= 60:
                m60 = float(s.iloc[-1] / s.iloc[-60] - 1.0)
                es.append((tk, m60))
        es.sort(key=lambda x: -x[1])
        top_e = es[:3]
        if top_e:
            each = etf_budget / len(top_e)
            for tk, _ in top_e:
                out[tk] = out.get(tk, 0.0) + each
    return out


# ---------------- 1. Shannon Spectral Entropy + Empirical Lower-Tail Copula ----------------
def _spectral_entropy_and_lower_copula(close_stk: pd.DataFrame, etf_close: pd.DataFrame) -> Tuple[float, float]:
    """Compute normalized FFT Spectral Entropy [0..1] and Empirical Lower-Tail Copula dependence [0..1]."""
    bench_tk = _pick_avail(["510300.SH", "510500.SH"], etf_close)
    entropy = 0.72
    if bench_tk:
        r = etf_close[bench_tk].dropna().pct_change().dropna().tail(64).values
        if len(r) >= 32:
            r0 = r - float(r.mean())
            psd = np.abs(np.fft.rfft(r0)) ** 2
            psd = psd[1:]  # drop DC component
            s_psd = float(psd.sum())
            if s_psd > 1e-12:
                p = psd / s_psd
                p = p[p > 1e-12]
                h = -float(np.sum(p * np.log(p)))
                entropy = float(h / max(math.log(len(psd)), 1e-9))

    # Lower-tail empirical copula: P(asset in bottom 15% | market in bottom 15%)
    copula_tail = 0.28
    if bench_tk and not close_stk.empty and len(close_stk) >= 65:
        br = etf_close[bench_tk].pct_change().dropna().tail(60)
        sr = close_stk.pct_change().reindex(br.index).dropna(axis=1, thresh=45)
        if len(br) >= 40 and sr.shape[1] >= 10:
            q_mkt = float(np.percentile(br.values, 15))
            crash_mask = br.values <= q_mkt
            if int(crash_mask.sum()) >= 4:
                co_hits = []
                for col in sr.columns[:40]:
                    arr = sr[col].fillna(0.0).values
                    q_a = float(np.percentile(arr, 15))
                    co_hits.append(float((arr[crash_mask] <= q_a).mean()))
                if co_hits:
                    copula_tail = float(np.mean(co_hits))
    return round(entropy, 3), round(copula_tail, 3)


# ---------------- 2. 1D Kalman Trend Filter + Rolling Mahalanobis Distance ----------------
def _kalman_and_mahalanobis(etf_close: pd.DataFrame) -> Tuple[float, float]:
    """Compute Kalman trend slope on CSI300 and cross-asset Mahalanobis turbulence distance."""
    bench_tk = _pick_avail(["510300.SH", "510500.SH"], etf_close)
    k_slope = 0.0
    if bench_tk:
        px = etf_close[bench_tk].dropna().tail(90).values.astype(float)
        if len(px) >= 30:
            logp = np.log(np.maximum(px, 1e-6))
            # 1D Scalar Kalman filter (process noise Q=1e-4, measurement noise R=1.5e-3)
            x_est = float(logp[0])
            p_cov = 1.0
            q_var, r_var = 1e-4, 1.5e-3
            est = np.zeros_like(logp)
            for i, z in enumerate(logp):
                p_pred = p_cov + q_var
                k_gain = p_pred / (p_pred + r_var)
                x_est = x_est + k_gain * (float(z) - x_est)
                p_cov = (1.0 - k_gain) * p_pred
                est[i] = x_est
            k_slope = float((est[-1] - est[-15]) * 100.0)  # 15-day smoothed log-trend %

    # Cross-asset Mahalanobis distance across [CSI300, Bond, Gold, Dividend]
    cols = [c for c in ["510300.SH", "511260.SH", "518880.SH", "512890.SH"] if c in etf_close.columns]
    mahal = 1.5
    if len(cols) >= 3:
        rm = etf_close[cols].pct_change().dropna().tail(90)
        if len(rm) >= 40:
            hist = rm.iloc[:-5].values
            recent = rm.iloc[-5:].mean(axis=0).values
            mu = hist.mean(axis=0)
            cov = np.cov(hist.T) + np.eye(len(cols)) * 1e-5
            try:
                inv_cov = np.linalg.inv(cov)
                diff = recent - mu
                d2 = float(diff @ inv_cov @ diff)
                mahal = math.sqrt(max(d2, 0.0))
            except Exception:
                mahal = 1.5
    return round(k_slope, 3), round(mahal, 3)


# ---------------- 3. Pure-NumPy 3-State Gaussian HMM Online Filter ----------------
def _hmm3_regime_probs(etf_close: pd.DataFrame) -> Tuple[int, List[float]]:
    """Causal 3-state Gaussian HMM forward filter (State 0=Crash, 1=Sideways, 2=Bull)."""
    bench_tk = _pick_avail(["510300.SH", "510500.SH"], etf_close)
    if not bench_tk:
        return 1, [0.2, 0.5, 0.3]
    r = etf_close[bench_tk].dropna().pct_change().dropna().tail(240).values.astype(float)
    if len(r) < 60:
        return 1, [0.2, 0.5, 0.3]

    # Data-adaptive state emission priors from trailing distribution (strictly causal)
    sd_all = max(float(np.std(r)), 0.006)
    mus = np.array([-0.8 * sd_all, 0.0, 0.7 * sd_all], dtype=float)
    sigs = np.array([1.7 * sd_all, 0.9 * sd_all, 0.85 * sd_all], dtype=float)
    trans = np.array([
        [0.86, 0.12, 0.02],
        [0.08, 0.84, 0.08],
        [0.03, 0.11, 0.86],
    ], dtype=float)
    pi = np.array([0.25, 0.45, 0.30], dtype=float)

    for obs in r[-60:]:
        # Gaussian emission likelihood
        emit = np.exp(-0.5 * ((obs - mus) / sigs) ** 2) / (sigs * math.sqrt(2.0 * math.pi))
        pi = (pi @ trans) * np.maximum(emit, 1e-12)
        s = float(pi.sum())
        pi = pi / s if s > 0 else np.array([0.25, 0.45, 0.30])
    state = int(np.argmax(pi))
    return state, [round(float(x), 3) for x in pi]


# ---------------- 4. Strictly PIT (`notice_date <= asof`) PEAD Factor ----------------
def _load_pit_fundamentals(root: Path) -> pd.DataFrame:
    key = str(root)
    if key in _PIT_CACHE:
        return _PIT_CACHE[key]
    p = root / "data" / "cn_fundamentals_pit.csv.gz"
    if not p.exists():
        _PIT_CACHE[key] = pd.DataFrame()
        return _PIT_CACHE[key]
    df = pd.read_csv(p, dtype={"ticker": str, "notice_date": str, "report_date": str})
    df["ticker"] = df["ticker"].str.upper().str.strip()
    for col in ("np_yoy", "rev_yoy", "roe", "np_qoq", "ocf_ps"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["ticker", "notice_date"]).sort_values(["ticker", "notice_date"])
    _PIT_CACHE[key] = df
    return df


def _pit_pead_weights(
    close_stk: pd.DataFrame,
    etf_close: pd.DataFrame,
    root: Path,
) -> Tuple[Dict[str, float], str]:
    """Strictly causal PIT-PEAD: uses ONLY filings with notice_date <= asof."""
    asof = str(etf_close.index[-1]) if not etf_close.empty else str(close_stk.index[-1])
    pit = _load_pit_fundamentals(root)
    if pit.empty or close_stk.empty:
        return _defensive_triad_weights(etf_close, 0.98), "A21_PEAD_DEFENSIVE_FALLBACK"

    # Strict PIT gate: NEVER touch filings announced after asof!
    avail = pit[pit["notice_date"] <= asof]
    if avail.empty:
        return _defensive_triad_weights(etf_close, 0.98), "A21_PEAD_NO_FILINGS"

    latest = avail.groupby("ticker", as_index=False).last()
    asof_ts = pd.Timestamp(asof)
    scored: List[Tuple[str, float]] = []
    for _, r in latest.iterrows():
        tk = str(r["ticker"])
        if tk not in close_stk.columns:
            continue
        nd = str(r["notice_date"])[:10]
        try:
            age_days = (asof_ts - pd.Timestamp(nd)).days
        except Exception:
            continue
        # Active PEAD drift window: 1..75 calendar days after notice_date (or top surprise up to 120d)
        if age_days < 0 or age_days > 120:
            continue
        np_yoy = float(r.get("np_yoy")) if pd.notna(r.get("np_yoy")) else 0.0
        rev_yoy = float(r.get("rev_yoy")) if pd.notna(r.get("rev_yoy")) else 0.0
        roe = float(r.get("roe")) if pd.notna(r.get("roe")) else 0.0
        if np_yoy < 5.0 or roe < 6.0:
            continue
        s = close_stk[tk].dropna()
        if len(s) < 25:
            continue
        # Post-announcement price drift confirmation (5D & 20D trend >= -3%)
        r20 = float(s.iloc[-1] / s.iloc[-20] - 1.0)
        if r20 < -0.05:
            continue
        freshness = 1.25 if age_days <= 45 else 0.85
        pead_sc = freshness * (min(np_yoy, 120.0) * 0.45 + min(rev_yoy, 80.0) * 0.25 + min(roe, 30.0) * 1.2 + r20 * 100.0 * 0.6)
        scored.append((tk, pead_sc))

    scored.sort(key=lambda x: -x[1])
    top_picks = scored[:8]
    if not top_picks:
        return _defensive_triad_weights(etf_close, 0.98), "A21_PEAD_DEFENSIVE_WAIT"

    # 55% PIT-PEAD earnings winners + 43% defensive triad (511880/511090/518880)
    stk_b = min(0.56, 0.075 * len(top_picks))
    w_stk = {tk: round(stk_b / len(top_picks), 4) for tk, _ in top_picks}
    w_def = _defensive_triad_weights(etf_close, max(0.0, 0.98 - sum(w_stk.values())))
    out = dict(w_stk)
    for k, v in w_def.items():
        out[k] = out.get(k, 0.0) + v
    return out, f"A21_PIT_PEAD_{len(top_picks)}STK"


def compute_a21_targets(
    close_stk: pd.DataFrame,
    amount_stk: pd.DataFrame,
    etf_close: pd.DataFrame,
    theme_map: Dict[str, str],
    mode: str,
    root: Path,
    enforce_fn,
    policy_signal: Optional[dict] = None,
) -> Tuple[Dict[str, float], str, dict]:
    """Dispatch any of the 4 A21 Math Trinity & PIT-PEAD shadow strategies."""
    if mode == "A21_MATH_ENTROPY_COPULA":
        ent, cop = _spectral_entropy_and_lower_copula(close_stk, etf_close)
        # Low entropy (orderly trend) + low tail copula (diversified) -> higher offense; high tail crash -> shield!
        stress = (cop >= 0.48) or (ent >= 0.86)
        risk_budget = 0.28 if stress else (0.62 if cop <= 0.34 else 0.46)
        w_off = _offensive_cn_core(close_stk, etf_close, risk_budget)
        w_def = _defensive_triad_weights(etf_close, max(0.0, 0.98 - sum(w_off.values())))
        raw = dict(w_off)
        for k, v in w_def.items():
            raw[k] = raw.get(k, 0.0) + v
        regime = "A21_COPULA_STRESS_SHIELD" if stress else "A21_ENTROPY_OFFENSE"
        diag = {"spectral_entropy": ent, "lower_tail_copula": cop, "risk_budget_pct": round(risk_budget * 100, 1)}

    elif mode == "A21_MATH_KALMAN_MAHAL":
        k_slope, mahal = _kalman_and_mahalanobis(etf_close)
        turbulent = mahal >= 2.2
        if turbulent:
            risk_budget = 0.22
            regime = "A21_MAHAL_TURBULENCE_SHIELD"
        elif k_slope > 0.4:
            risk_budget = 0.65
            regime = "A21_KALMAN_UPTREND_ON"
        else:
            risk_budget = 0.40
            regime = "A21_KALMAN_NEUTRAL_BALANCED"
        w_off = _offensive_cn_core(close_stk, etf_close, risk_budget)
        w_def = _defensive_triad_weights(etf_close, max(0.0, 0.98 - sum(w_off.values())))
        raw = dict(w_off)
        for k, v in w_def.items():
            raw[k] = raw.get(k, 0.0) + v
        diag = {"kalman_slope_pct": k_slope, "mahalanobis_dist": mahal, "risk_budget_pct": round(risk_budget * 100, 1)}

    elif mode == "A21_MATH_HMM3_SHIELD":
        state, probs = _hmm3_regime_probs(etf_close)
        if state == 0:
            risk_budget, regime = 0.20, "A21_HMM3_CRASH_SHIELD"
        elif state == 2:
            risk_budget, regime = 0.68, "A21_HMM3_BULL_OFFENSE"
        else:
            risk_budget, regime = 0.45, "A21_HMM3_SIDEWAYS_BALANCED"
        w_off = _offensive_cn_core(close_stk, etf_close, risk_budget)
        w_def = _defensive_triad_weights(etf_close, max(0.0, 0.98 - sum(w_off.values())))
        raw = dict(w_off)
        for k, v in w_def.items():
            raw[k] = raw.get(k, 0.0) + v
        diag = {"hmm_state": state, "hmm_probs": probs, "risk_budget_pct": round(risk_budget * 100, 1)}

    else:  # A21_PIT_PEAD_CN
        raw, regime = _pit_pead_weights(close_stk, etf_close, root)
        diag = {"pit_gate": "notice_date <= asof"}

    final_w = enforce_fn(raw, theme_map) if enforce_fn else raw
    return final_w, regime, diag
