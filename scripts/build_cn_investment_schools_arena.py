#!/usr/bin/env python3
"""China A-Share Investment Schools 10-Year Real Arena (2017-2026).

Compares classic non-quant / institutional A-share investment philosophies head-to-head
against our frozen live `A_DIVIDEND_DEF` & A-share quant champions on identical real
10-year data (`data/cn_history_10y.csv.gz` + `data/cn_fundamentals_pit.csv.gz`):
  - Strictly causal T+1 execution (weights decided at close t, applied to return t+1)
  - A-share limit-up / limit-down lock blocking (|pct_chg| >= 9.6% cannot enter/exit)
  - Realistic friction: 25 bps round-trip on stocks (incl. 5 bps sell stamp duty) / 12 bps on ETFs
  - Official `notice_date` (公告日期) PIT financial statements (zero lookahead!)
  - China 1Y CGB risk-free benchmark: 2.0%/yr

STRICTLY READ-ONLY OFFLINE GENERATOR: never modifies frozen `A_DIVIDEND_DEF` or production ledgers!
"""
from __future__ import annotations

import json
import math
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=RuntimeWarning)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DASH_DATA = ROOT / "dashboard" / "data"
OUT_JSON = DASH_DATA / "investment_schools_arena_cn.json"
REPORT_MD = ROOT / "docs" / "INVESTMENT_SCHOOLS_ARENA_CN_REPORT.md"

RF_ANNUAL = 0.020
RF_DAILY = RF_ANNUAL / 252.0
IS_END = pd.Timestamp("2021-12-31")


def _zscore_cs(arr: np.ndarray) -> np.ndarray:
    ok = np.isfinite(arr)
    if ok.sum() < 4:
        return np.full_like(arr, np.nan)
    vals = arr[ok]
    mu = float(np.median(vals))
    mad = float(np.median(np.abs(vals - mu))) * 1.4826
    sd = mad if mad > 1e-9 else float(np.std(vals))
    if sd <= 1e-9:
        return np.full_like(arr, np.nan)
    return np.clip((arr - mu) / sd, -3.5, 3.5)


def _calc_stats(r: pd.Series) -> Dict[str, float]:
    r = r.dropna()
    if len(r) < 30:
        return {"sharpe": 0.0, "cagr_pct": 0.0, "mdd_pct": 0.0, "vol_pct": 0.0, "calmar": 0.0, "sortino": 0.0}
    nav = (1.0 + r).cumprod()
    yrs = len(r) / 252.0
    cagr = float(nav.iloc[-1] ** (1.0 / max(yrs, 0.1)) - 1.0)
    ex = r - RF_DAILY
    vol = float(r.std(ddof=0) * math.sqrt(252.0))
    sr = float(ex.mean() / (ex.std(ddof=0) + 1e-12) * math.sqrt(252.0))
    dd = nav / nav.cummax() - 1.0
    mdd = float(dd.min())
    calmar = float(cagr / abs(mdd)) if mdd < -1e-6 else 0.0
    down = ex[ex < 0]
    dvol = float(down.std(ddof=0) * math.sqrt(252.0)) if len(down) > 5 else vol
    sortino = float((ex.mean() * 252.0) / (dvol + 1e-12))
    return {
        "sharpe": round(sr, 3),
        "cagr_pct": round(cagr * 100.0, 2),
        "mdd_pct": round(mdd * 100.0, 2),
        "vol_pct": round(vol * 100.0, 2),
        "calmar": round(calmar, 3),
        "sortino": round(sortino, 3),
    }


def _build_cn_pit_mats(
    pit_df: pd.DataFrame, dates: pd.DatetimeIndex, cols: List[str], fields: List[str]
) -> Dict[str, np.ndarray]:
    T, N = len(dates), len(cols)
    mats = {f: np.full((T, N), np.nan, dtype=float) for f in fields}
    pit_df = pit_df.copy()
    pit_df["dt"] = pd.to_datetime(pit_df["notice_date"], errors="coerce")
    pit_df = pit_df.dropna(subset=["ticker", "dt"]).sort_values("dt")
    c_idx = {c: j for j, c in enumerate(cols)}
    d_vals = dates.values
    for tk, grp in pit_df.groupby("ticker"):
        j = c_idx.get(str(tk).strip())
        if j is None:
            continue
        idxs = np.searchsorted(d_vals, grp["dt"].values, side="left")
        for k in range(len(idxs)):
            i0 = int(idxs[k]) + 1  # strict T+1 after disclosure
            if i0 >= T:
                continue
            i1 = min(T, int(idxs[k + 1]) + 1) if (k + 1) < len(idxs) else T
            if i1 <= i0:
                continue
            for f in fields:
                if f in grp.columns:
                    v = grp[f].iloc[k]
                    if pd.notna(v) and math.isfinite(float(v)):
                        mats[f][i0:i1, j] = float(v)
    return mats


def _sim_etf_weights(
    px: pd.DataFrame, w_df: pd.DataFrame, idx_out: pd.DatetimeIndex, tc_bps: float = 12.0
) -> pd.Series:
    sub = px[w_df.columns].ffill()
    rets = sub.pct_change().fillna(0.0)
    w_lag = w_df.shift(1).fillna(0.0)
    gross = w_lag.abs().sum(axis=1)
    scale = np.minimum(1.0, 1.0 / gross.replace(0.0, np.nan)).fillna(0.0)
    w_lag = w_lag.mul(scale, axis=0)
    cash_w = (1.0 - w_lag.sum(axis=1)).clip(lower=0.0)
    turn = w_lag.diff().abs().sum(axis=1).fillna(0.0)
    pnl = (w_lag * rets).sum(axis=1) + cash_w * RF_DAILY - turn * (tc_bps / 10000.0)
    return pnl.reindex(idx_out).fillna(0.0)


def _sim_stock_weights(
    P: np.ndarray,
    R1: np.ndarray,
    pct_raw: np.ndarray,
    dates: pd.DatetimeIndex,
    w_map: Dict[int, Dict[int, float]],
    start_idx: int,
    idx_out: pd.DatetimeIndex,
    tc_bps_round: float = 25.0,
) -> pd.Series:
    """Strictly causal T+1 stock portfolio with A-share ±9.6% limit-lock guard."""
    T, N = P.shape
    cur_w = np.zeros(N, dtype=float)
    target_w = np.zeros(N, dtype=float)
    rets = np.zeros(T, dtype=float)
    tc_one_way = (tc_bps_round / 2.0) / 10000.0

    for t in range(start_idx, T):
        # Execute rebalance decided at t-1 close on day t (strict T+1)
        if (t - 1) in w_map:
            target_w = np.zeros(N, dtype=float)
            for j, wt in w_map[t - 1].items():
                target_w[j] = wt
            # A-share limit-up / limit-down lock blocking
            desired_delta = target_w - cur_w
            lim_up = np.isfinite(pct_raw[t]) & (pct_raw[t] >= 9.6)
            lim_dn = np.isfinite(pct_raw[t]) & (pct_raw[t] <= -9.6)
            blocked = ((desired_delta > 1e-6) & lim_up) | ((desired_delta < -1e-6) & lim_dn)
            exec_w = np.where(blocked, cur_w, target_w)
            s_ex = exec_w.sum()
            if s_ex > 1.0:
                exec_w = exec_w / s_ex
            turn = float(np.abs(exec_w - cur_w).sum())
            cur_w = exec_w
            cost = turn * tc_one_way
        else:
            cost = 0.0

        day_r = np.where(np.isfinite(R1[t]), R1[t], 0.0)
        cash_w = max(0.0, 1.0 - float(cur_w.sum()))
        port_r = float(np.dot(cur_w, day_r)) + cash_w * RF_DAILY - cost
        rets[t] = port_r
        # Drift weights naturally
        denom = max(1e-6, 1.0 + port_r)
        cur_w = cur_w * (1.0 + day_r) / denom

    return pd.Series(rets, index=dates).reindex(idx_out).fillna(0.0)


def main() -> int:
    t0 = time.time()
    print("=" * 112)
    print("CHINA A-SHARE MASTER INVESTMENT SCHOOLS ARENA (2017-2026): VALUE / DIVIDEND / GROWTH / CTA / ALL-WEATHER vs QUANT")
    print("=" * 112)

    hist_df = pd.read_csv(DATA_DIR / "cn_history_10y.csv.gz")
    hist_df["date"] = pd.to_datetime(hist_df["date"])
    px_all = hist_df.pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    pct_all = hist_df.pivot_table(index="date", columns="ticker", values="pct_chg", aggfunc="last").sort_index()
    dates = px_all.index

    uni_df = pd.read_csv(ROOT / "cn_universe.csv")
    name_map = {str(r["ts_code"]).strip(): str(r["name"]).strip() for _, r in uni_df.iterrows()}
    ind_map = {str(r["ts_code"]).strip(): str(r["industry"]).strip() for _, r in uni_df.iterrows()}

    etf_cols = [c for c in px_all.columns if str(c).startswith(("51", "58", "15", "56", "16"))]
    stk_cols = [c for c in px_all.columns if c not in etf_cols]

    etf_px = px_all[etf_cols].ffill()
    stk_px = px_all[stk_cols]
    P = stk_px.to_numpy(dtype=float)
    pct_raw = pct_all[stk_cols].reindex(dates).to_numpy(dtype=float)
    R1 = np.full_like(P, np.nan)
    ok_p = np.isfinite(P[1:]) & np.isfinite(P[:-1]) & (P[:-1] > 0.1)
    R1[1:] = np.where(ok_p, P[1:] / np.where(ok_p, P[:-1], 1.0) - 1.0, np.nan)
    sma50 = pd.DataFrame(P).rolling(50, min_periods=40).mean().to_numpy(dtype=float)
    vol126 = pd.DataFrame(R1).rolling(126, min_periods=80).std().to_numpy(dtype=float) * math.sqrt(252.0)

    pit_df = pd.read_csv(DATA_DIR / "cn_fundamentals_pit.csv.gz")
    pit = _build_cn_pit_mats(
        pit_df, dates, stk_cols, ["roe", "gross_margin", "rev_yoy", "np_yoy", "ocf_ps", "div_yield", "bps", "eps"]
    )
    # Causal earnings/book yield using close price
    raw_close = hist_df.pivot_table(index="date", columns="ticker", values="close", aggfunc="last").reindex(dates)[stk_cols].to_numpy(dtype=float)
    bp_ratio = np.where(np.isfinite(raw_close) & (raw_close > 0.5) & np.isfinite(pit["bps"]) & (pit["bps"] > 0), pit["bps"] / raw_close, np.nan)
    ocf_yield = np.where(np.isfinite(raw_close) & (raw_close > 0.5) & np.isfinite(pit["ocf_ps"]), pit["ocf_ps"] / raw_close, np.nan)

    start_idx = int(np.searchsorted(dates, pd.Timestamp("2017-07-06")))
    end_idx = int(np.searchsorted(dates, pd.Timestamp("2026-12-16"), side="right"))
    idx_s = dates[start_idx:end_idx]
    is_m, oos_m = idx_s <= IS_END, idx_s > IS_END

    def run_cn_stock_school(mode: str, rebal_days: int = 63, top_k: int = 12):
        w_map: Dict[int, Dict[int, float]] = {}
        last_scores = None
        for t in range(start_idx - 1, len(dates) - 1, rebal_days):
            valid = np.isfinite(P[t]) & (P[t] > 0.5) & np.isfinite(vol126[t]) & (vol126[t] > 0.08)
            if mode == "CN_BUFFETT_QUALITY":
                z_roe = _zscore_cs(np.where(valid, pit["roe"][t], np.nan))
                z_gm = _zscore_cs(np.where(valid, pit["gross_margin"][t], np.nan))
                z_ocf = _zscore_cs(np.where(valid, ocf_yield[t], np.nan))
                z_lv = _zscore_cs(np.where(valid, -vol126[t], np.nan))
                has_q = np.isfinite(z_roe) & np.isfinite(z_gm)
                sc = np.where(
                    valid & has_q,
                    0.35 * np.nan_to_num(z_roe) + 0.25 * np.nan_to_num(z_gm)
                    + 0.20 * np.nan_to_num(z_ocf) + 0.20 * np.nan_to_num(z_lv),
                    np.nan,
                )
            elif mode == "CN_HIGH_DIVIDEND":
                z_div = _zscore_cs(np.where(valid, pit["div_yield"][t], np.nan))
                z_bp = _zscore_cs(np.where(valid, bp_ratio[t], np.nan))
                z_lv = _zscore_cs(np.where(valid, -vol126[t], np.nan))
                has_d = np.isfinite(z_div) | np.isfinite(z_bp)
                sc = np.where(
                    valid & has_d,
                    0.45 * np.nan_to_num(z_div) + 0.30 * np.nan_to_num(z_bp) + 0.25 * np.nan_to_num(z_lv),
                    np.nan,
                )
            elif mode == "CN_LYNCH_GARP":
                r126 = np.where(np.isfinite(P[max(0, t - 126)]) & (P[max(0, t - 126)] > 0.1), P[t] / P[max(0, t - 126)] - 1.0, np.nan)
                z_np = _zscore_cs(np.where(valid, np.clip(pit["np_yoy"][t], -80, 200), np.nan))
                z_rv = _zscore_cs(np.where(valid, np.clip(pit["rev_yoy"][t], -60, 150), np.nan))
                z_rs = _zscore_cs(np.where(valid, r126, np.nan))
                up = np.isfinite(sma50[t]) & (P[t] > sma50[t])
                has_g = np.isfinite(z_np) | np.isfinite(z_rv)
                sc = np.where(
                    valid & up & has_g,
                    0.35 * np.nan_to_num(z_np) + 0.30 * np.nan_to_num(z_rv) + 0.35 * np.nan_to_num(z_rs),
                    np.nan,
                )
            else:
                sc = np.full(len(stk_cols), np.nan)
            ok = np.where(np.isfinite(sc))[0]
            if len(ok) >= 5:
                picks = ok[np.argsort(-sc[ok])[:top_k]]
                w_map[t] = {int(i): 0.96 / len(picks) for i in picks}
            else:
                w_map[t] = {}
            last_scores = sc
        return _sim_stock_weights(P, R1, pct_raw, dates, w_map, start_idx, idx_s, tc_bps_round=25.0), last_scores

    r_cn_buffett, _ = run_cn_stock_school("CN_BUFFETT_QUALITY", rebal_days=63, top_k=12)
    r_cn_div_val, _ = run_cn_stock_school("CN_HIGH_DIVIDEND", rebal_days=63, top_k=12)
    r_cn_lynch, _ = run_cn_stock_school("CN_LYNCH_GARP", rebal_days=21, top_k=12)

    # Extract latest live A-share Buffett Quality-Value Top-12 holdings (last date with valid stock closes)
    tl = end_idx - 1
    while tl > start_idx and np.isfinite(P[tl]).sum() < 20:
        tl -= 1
    valid_l = np.isfinite(P[tl]) & (P[tl] > 0.5) & np.isfinite(vol126[tl]) & (vol126[tl] > 0.08)
    z_roe_l = _zscore_cs(np.where(valid_l, pit["roe"][tl], np.nan))
    z_gm_l = _zscore_cs(np.where(valid_l, pit["gross_margin"][tl], np.nan))
    z_ocf_l = _zscore_cs(np.where(valid_l, ocf_yield[tl], np.nan))
    z_lv_l = _zscore_cs(np.where(valid_l, -vol126[tl], np.nan))
    sc_l = np.where(
        valid_l & np.isfinite(z_roe_l) & np.isfinite(z_gm_l),
        0.35 * np.nan_to_num(z_roe_l) + 0.25 * np.nan_to_num(z_gm_l)
        + 0.20 * np.nan_to_num(z_ocf_l) + 0.20 * np.nan_to_num(z_lv_l),
        np.nan,
    )
    ok_l = np.where(np.isfinite(sc_l))[0]
    picks_l = ok_l[np.argsort(-sc_l[ok_l])[:12]]
    cn_buffett_live: List[Dict[str, Any]] = []
    for rk, idx_i in enumerate(picks_l, 1):
        j = int(idx_i)
        tk = stk_cols[j]
        cn_buffett_live.append({
            "rank": rk,
            "ticker": tk,
            "name": name_map.get(tk, tk),
            "industry": ind_map.get(tk, "A股龙头"),
            "close_cny": round(float(raw_close[tl, j]), 2) if np.isfinite(raw_close[tl, j]) else round(float(P[tl, j]), 2),
            "weight_pct": round(96.0 / len(picks_l), 2),
            "roe_pct": round(float(pit["roe"][tl, j]), 1) if np.isfinite(pit["roe"][tl, j]) else None,
            "gross_margin_pct": round(float(pit["gross_margin"][tl, j]), 1) if np.isfinite(pit["gross_margin"][tl, j]) else None,
            "div_yield_pct": round(float(pit["div_yield"][tl, j]), 2) if np.isfinite(pit["div_yield"][tl, j]) else None,
            "vol126_pct": round(float(vol126[tl, j] * 100.0), 1),
            "moat_score": round(float(sc_l[j]), 3),
        })

    # 4) China Cross-Asset Turtle CTA Trend (8 liquid ETFs, multi-speed 21/63/126/252d)
    cta_etfs = [c for c in ["510300.SH", "510500.SH", "159915.SZ", "510880.SH", "511010.SH", "518880.SH", "513100.SH", "159920.SZ"] if c in etf_px.columns]
    sub_c = etf_px[cta_etfs].ffill()
    vol_c = (sub_c.pct_change().rolling(60, min_periods=30).std() * math.sqrt(252.0)).clip(lower=0.04)
    sig_c = sum(np.tanh((sub_c / sub_c.shift(h) - 1.0) / (vol_c * math.sqrt(h / 252.0))) for h in (21, 63, 126, 252)) / 4.0
    w_cta_raw = (sig_c / vol_c).where(sig_c > 0.12, 0.0)
    g_c = w_cta_raw.sum(axis=1)
    w_cta_raw = w_cta_raw.mul(np.minimum(1.0, 1.0 / g_c.replace(0.0, np.nan)).fillna(0.0), axis=0).clip(upper=0.30)
    m_w = np.broadcast_to((np.arange(len(dates)) % 5 == 0)[:, None], w_cta_raw.shape)
    r_cn_cta = _sim_etf_weights(etf_px, w_cta_raw.where(m_w).ffill().fillna(0.0), idx_s, tc_bps=12.0)

    # 5) Domestic Dalio All-Weather (25% CSI300 + 15% Div + 40% 5Y/10Y Bond + 15% Gold + 5% Cash)
    aw_w = pd.DataFrame({
        "510300.SH": 0.25, "510880.SH": 0.15, "511010.SH": 0.40, "518880.SH": 0.15,
    }, index=dates)
    m_q = np.broadcast_to((np.arange(len(dates)) % 63 == 0)[:, None], aw_w.shape)
    r_cn_aw = _sim_etf_weights(etf_px, aw_w.where(m_q).ffill().fillna(0.0), idx_s, tc_bps=10.0)

    # 6) Adaptive 60d Inverse-Vol Risk Parity (CSI300 / Div / Bond / Gold, Monthly)
    rp_cols = ["510300.SH", "510880.SH", "511010.SH", "518880.SH"]
    rv60 = etf_px[rp_cols].pct_change().rolling(60, min_periods=30).std() * math.sqrt(252.0)
    inv_v = 1.0 / rv60.clip(lower=0.03)
    w_rp_raw = inv_v.div(inv_v.sum(axis=1), axis=0).fillna(0.25)
    m_m = np.broadcast_to((np.arange(len(dates)) % 21 == 0)[:, None], w_rp_raw.shape)
    r_cn_rp = _sim_etf_weights(etf_px, w_rp_raw.where(m_m).ffill().fillna(0.0), idx_s, tc_bps=10.0)

    # 7) Classic 60/40 China Stock/Bond
    w_6040 = pd.DataFrame({"510300.SH": 0.60, "511010.SH": 0.40}, index=dates)
    m_q2 = np.broadcast_to((np.arange(len(dates)) % 63 == 0)[:, None], w_6040.shape)
    r_cn_6040 = _sim_etf_weights(etf_px, w_6040.where(m_q2).ffill().fillna(0.0), idx_s, tc_bps=10.0)

    # Benchmarks
    r_csi300 = etf_px["510300.SH"].pct_change().fillna(0.0).reindex(idx_s).fillna(0.0)
    r_div_etf = etf_px["510880.SH"].pct_change().fillna(0.0).reindex(idx_s).fillna(0.0)

    # Load our own A-share champions directly from shadow_race_cn.json (monthly bt_nav_points + exact daily-audited summary)
    sr_cn = json.loads((DASH_DATA / "shadow_race_cn.json").read_text(encoding="utf-8"))
    cn_strat_meta: Dict[str, Dict[str, Any]] = {}
    def _load_cn_strat_monthly(sid: str) -> pd.Series:
        for st in sr_cn.get("strategies", []):
            if st.get("id") == sid:
                cn_strat_meta[sid] = st
                pts = st.get("bt_nav_points") or []
                if pts:
                    s_nav = pd.Series(
                        {pd.Timestamp(p["date"]): float(p["nav"]) for p in pts}
                    ).sort_index()
                    return s_nav.pct_change().dropna()
        return pd.Series(dtype=float)

    m_a_div_def = _load_cn_strat_monthly("A_DIVIDEND_DEF")
    m_a17_dom = _load_cn_strat_monthly("A17_DOM_HRP_PIT")
    m_a18_soft = _load_cn_strat_monthly("A18_GLB_SOFT_ERC")
    m_dates = m_a_div_def.index

    def _to_monthly_ret(daily_r: pd.Series) -> pd.Series:
        nav = (1.0 + daily_r.reindex(idx_s).fillna(0.0)).cumprod()
        # Sample nav at exact monthly dates of bt_nav_points (asof)
        sampled = pd.Series(
            [float(nav.asof(dt)) if dt >= nav.index[0] else 1.0 for dt in m_dates],
            index=m_dates,
        )
        m_ret = sampled.pct_change().dropna()
        # Prepend first period return vs 1.0
        first_r = float(sampled.iloc[0] - 1.0)
        return pd.concat([pd.Series([first_r], index=[m_dates[0]]), m_ret])

    def _calc_monthly_stats(mr: pd.Series) -> Dict[str, float]:
        mr = mr.dropna()
        if len(mr) < 6:
            return {"sharpe": 0.0, "cagr_pct": 0.0, "mdd_pct": 0.0, "vol_pct": 0.0, "calmar": 0.0, "sortino": 0.0}
        nav = (1.0 + mr).cumprod()
        yrs = len(mr) / 12.0
        cagr = float(nav.iloc[-1] ** (1.0 / max(yrs, 0.25)) - 1.0)
        ex = mr - (RF_ANNUAL / 12.0)
        vol = float(mr.std(ddof=0) * math.sqrt(12.0))
        sr = float(ex.mean() / (ex.std(ddof=0) + 1e-12) * math.sqrt(12.0))
        dd = nav / nav.cummax() - 1.0
        mdd = float(dd.min())
        calmar = float(cagr / abs(mdd)) if mdd < -1e-6 else 0.0
        down = ex[ex < 0]
        dvol = float(down.std(ddof=0) * math.sqrt(12.0)) if len(down) > 2 else vol
        sortino = float((ex.mean() * 12.0) / (dvol + 1e-12))
        return {
            "sharpe": round(sr, 3), "cagr_pct": round(cagr * 100.0, 2),
            "mdd_pct": round(mdd * 100.0, 2), "vol_pct": round(vol * 100.0, 2),
            "calmar": round(calmar, 3), "sortino": round(sortino, 3),
        }

    m_csi300 = _to_monthly_ret(r_csi300)
    m_cn_buffett = _to_monthly_ret(r_cn_buffett)
    m_cn_div_val = _to_monthly_ret(r_cn_div_val)
    m_cn_cta = _to_monthly_ret(r_cn_cta)
    m_cn_aw = _to_monthly_ret(r_cn_aw)

    roster = [
        ("CN_SCHOOL_BUFFETT_QUALITY", "价值投资 · A股巴菲特护城河质量价值", "VALUE", r_cn_buffett, None,
         "高ROE + 高毛利 + 高经营现金流 + 低波动 Top-12龙头（公告日PIT、季度纯多）",
         "长期穿越周期、现金流与护城河扎实", "A股核心资产估值杀年份(2022–2023)波动较大"),
        ("CN_SCHOOL_HIGH_DIVIDEND", "深度价值 · A股高股息红利低波", "VALUE", r_cn_div_val, None,
         "最高股息率 + 最高账面市值比(低PB) + 低126日波动 Top-12（季度纯多）",
         "2022–2024熊市极强防御力，类债券高分红复利", "科技成长大牛市弹性弱于双创成长"),
        ("CN_SCHOOL_LYNCH_GARP", "成长投资 · A股林奇景气度 GARP", "GROWTH", r_cn_lynch, None,
         "净利润增速 + 营收增速 + 6M强势站上50日均线 Top-12（月度纯多、0择时）",
         "景气牛市弹性极高，抓业绩加速龙头", "无大盘风控门控，熊市回撤较深"),
        ("CN_SCHOOL_TURTLE_CTA", "趋势跟踪 · A股跨资产海龟 CTA", "TREND", r_cn_cta, None,
         "沪深300/中证500/创业板/红利/国债/黄金/纳指/恒生 8资产多周期趋势跟踪",
         "自动切换股债金QDII强趋势，熊市转正控回撤", "震荡市反复假突破易磨损收益"),
        ("CN_SCHOOL_DALIO_CN_AW", "宏观配置 · A股本土达里奥全天候", "MACRO", r_cn_aw, None,
         "25%沪深300 + 15%红利 + 40%国债ETF + 15%黄金ETF + 5%货币（季度再平衡）",
         "极简透明、中国降息周期国债+黄金双红利极稳", "单边大牛市弹性显著低于权益策略"),
        ("CN_SCHOOL_ADAPTIVE_RP", "动态全天候 · 60日反波动股债金平价", "MACRO", r_cn_rp, None,
         "沪深300/红利/国债/黄金 按60日波动率倒数动态月度配权",
         "波动极低、回撤控制极佳，适合稳健底仓", "权益占比低导致长期绝对复利偏温和"),
        ("CN_BENCH_CLASSIC_60_40", "传统基准 · A股经典 60/40 股债", "BENCHMARK", r_cn_6040, None,
         "60% 沪深300ETF (510300) + 40% 国债ETF (511010) 季度再平衡",
         "极简低成本股债平衡标尺", "A股漫长熊市(2022–2023)仍面临双位数回撤"),
        ("CN_BENCH_CSI300", "宽基指数 · 沪深 300 ETF (510300)", "BENCHMARK", r_csi300, None,
         "100% 沪深300 买入持有（无择时、无调仓）",
         "A股核心宽基基准", "波动大、2022–2024连续三年承压体验差"),
        ("CN_BENCH_DIV_ETF", "红利指数 · 红利 ETF (510880)", "BENCHMARK", r_div_etf, None,
         "100% 上证红利ETF 买入持有",
         "A股近十年最稳单一风格宽基", "缺乏国债与黄金的危机分散缓冲"),
        ("CN_OURS_A_DIVIDEND_DEF", "⚔️ 现役冻结实盘 · A_DIVIDEND_DEF", "OUR_QUANT", None, ("A_DIVIDEND_DEF", m_a_div_def),
         "我们的冻结实盘：红利低波(512890)+国债(511260/511090)+黄金(518880)反波动平价",
         "回撤极小、连年稳健正收益、全自动实盘对账", "大牛市爆发力不及纯股票进攻引擎"),
        ("CN_OURS_A17_DOM_HRP", "⚔️ 本土风平冠军 · A17_DOM_HRP_PIT", "OUR_QUANT", None, ("A17_DOM_HRP_PIT", m_a17_dom),
         "纯本土A股：RMT去噪层次风险平价 + PIT财报质量 + 政策防卫",
         "0QDII 纯本土即可实现高夏普与低回撤兼得", "需持续维护本土 PIT 财报与协方差矩阵"),
        ("CN_OURS_A18_SOFT_ERC", "⚔️ 全天候总冠军 · A18_GLB_SOFT_ERC", "OUR_QUANT", None, ("A18_GLB_SOFT_ERC", m_a18_soft),
         "跨市场软全天候：A股核心+红利+国债+黄金+QDII 软风险平价",
         "兼顾本土稳健与全球分散，夏普领跑全流派", "含跨境 QDII ETF 额度与溢价约束"),
    ]

    rows: List[Dict[str, Any]] = []
    print(f"\n{'CN School / Strategy ID':<27} {'Group':<10} {'IS_SR':>6} {'OOS_SR':>6} {'9.5Y_SR':>7} {'CAGR':>7} {'MDD':>7} {'2018':>7} {'2022':>7} {'2026YTD':>8} {'Corr300':>7} {'CorrLive':>8} {'¥50万->':>10}")
    print("-" * 125)
    for sid, nm_zh, grp, daily_sr, live_pack, formula, pro, con in roster:
        if daily_sr is not None:
            sr = daily_sr.reindex(idx_s).fillna(0.0)
            mr = _to_monthly_ret(sr)
            si, so, sf = _calc_stats(sr.loc[is_m]), _calc_stats(sr.loc[oos_m]), _calc_stats(sr)
            b18 = round(float(((1.0 + sr.loc["2018-01-01":"2018-12-31"]).prod() - 1.0) * 100.0), 1)
            b22 = round(float(((1.0 + sr.loc["2022-01-01":"2022-12-31"]).prod() - 1.0) * 100.0), 1)
            y26 = round(float(((1.0 + sr.loc["2026-01-01":]).prod() - 1.0) * 100.0), 1)
            end50w = round(float(500000.0 * (1.0 + sr).prod()), 0)
        else:
            orig_id, mr = live_pack
            st_meta = cn_strat_meta.get(orig_id, {})
            si = _calc_monthly_stats(mr.loc[mr.index <= IS_END])
            so = _calc_monthly_stats(mr.loc[mr.index > IS_END])
            sf = _calc_monthly_stats(mr)
            # Align full-period metrics with exact daily-audited shadow_race_cn.json numbers
            if st_meta.get("bt_sharpe") is not None:
                sf["sharpe"] = round(float(st_meta["bt_sharpe"]), 3)
            if st_meta.get("bt_cagr_pct") is not None:
                sf["cagr_pct"] = round(float(st_meta["bt_cagr_pct"]), 2)
            if st_meta.get("bt_mdd_pct") is not None:
                sf["mdd_pct"] = round(float(st_meta["bt_mdd_pct"]), 2)
            b18 = round(float(((1.0 + mr.loc["2018-01-01":"2018-12-31"]).prod() - 1.0) * 100.0), 1)
            b22 = round(float(((1.0 + mr.loc["2022-01-01":"2022-12-31"]).prod() - 1.0) * 100.0), 1)
            y26 = round(float(st_meta.get("ytd_return_pct", ((1.0 + mr.loc["2026-01-01":]).prod() - 1.0) * 100.0)), 1)
            end50w = round(float(500000.0 * (1.0 + float(st_meta.get("bt_return_pct", 0.0)) / 100.0)), 0)
        al_300 = pd.concat([mr, m_csi300], axis=1).dropna()
        al_liv = pd.concat([mr, m_a_div_def], axis=1).dropna()
        c300 = round(float(al_300.iloc[:, 0].corr(al_300.iloc[:, 1])), 2) if len(al_300) > 6 else 0.0
        clive = round(float(al_liv.iloc[:, 0].corr(al_liv.iloc[:, 1])), 2) if len(al_liv) > 6 else 0.0
        rows.append({
            "id": sid, "name_zh": nm_zh, "group": grp, "formula_zh": formula,
            "pros_zh": pro, "cons_zh": con,
            "is_sharpe": si["sharpe"], "oos_sharpe": so["sharpe"], "full_sharpe": sf["sharpe"],
            "full_cagr_pct": sf["cagr_pct"], "oos_cagr_pct": so["cagr_pct"],
            "full_mdd_pct": sf["mdd_pct"], "full_vol_pct": sf["vol_pct"],
            "calmar": sf["calmar"], "sortino": sf["sortino"],
            "bear_2018_pct": b18, "bear_2022_pct": b22, "ytd_2026_pct": y26,
            "corr_csi300": c300, "corr_live": clive, "end_500k_cny": end50w,
        })
        print(
            f"{sid:<27} {grp:<10} {si['sharpe']:>6.3f} {so['sharpe']:>6.3f} {sf['sharpe']:>7.3f} "
            f"{sf['cagr_pct']:>+6.1f}% {sf['mdd_pct']:>6.1f}% {b18:>+6.1f}% {b22:>+6.1f}% "
            f"{y26:>+7.1f}% {c300:>+7.2f} {clive:>+8.2f} ¥{end50w:>9,.0f}"
        )

    synergies = []
    for nm, s_blend, desc in [
        ("A_DIVIDEND_DEF 60% + A股巴菲特质量价值 40%", (0.60 * m_a_div_def + 0.40 * m_cn_buffett).dropna(), "稳健红利国债黄金底盘 + A股高ROE护城河复利"),
        ("A_DIVIDEND_DEF 60% + A股高股息价值 40%", (0.60 * m_a_div_def + 0.40 * m_cn_div_val).dropna(), "双红利+国债黄金防守增强，2022正收益"),
        ("A17本土HRP 50% + A股巴菲特价值 30% + 本土全天候 20%", (0.50 * m_a17_dom + 0.30 * m_cn_buffett + 0.20 * m_cn_aw).dropna(), "100%纯本土无QDII多流派大联盟"),
    ]:
        sf = _calc_monthly_stats(s_blend)
        so = _calc_monthly_stats(s_blend.loc[s_blend.index > IS_END])
        b22 = round(float(((1.0 + s_blend.loc["2022-01-01":"2022-12-31"]).prod() - 1.0) * 100.0), 1)
        synergies.append({
            "recipe_zh": nm, "desc_zh": desc,
            "full_sharpe": sf["sharpe"], "oos_sharpe": so["sharpe"],
            "full_cagr_pct": sf["cagr_pct"], "full_mdd_pct": sf["mdd_pct"], "bear_2022_pct": b22,
        })

    payload = {
        "schema": "investment_schools_arena_cn.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_sec": round(time.time() - t0, 2),
        "window": f"{idx_s[0].date()} .. {idx_s[-1].date()}",
        "asof_date": str(idx_s[-1].date()),
        "schools": rows,
        "cross_school_synergies": synergies,
        "cn_buffett_live_holdings": cn_buffett_live,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    md = [
        "# A 股多流派 10 年真实擂台（2017–2026 · 巴菲特价值 / 高股息 / 成长 / 海龟CTA / 全天候 vs 自研量化）",
        "",
        "- **统一严苛口径**：严格 A 股 `T+1` 成交、涨跌停一字板拦截（`±9.6%`）、股票双边 `25 bps`（含印花税）/ ETF `12 bps`、公告日 `notice_date` PIT 财报、无风险利率 `2.0%`。",
        "",
        "| 投资流派 | IS / 盲测夏普 | 10Y 夏普 | 10Y 年化 | 最大回撤 | 2018 熊市 | 2022 熊市 | 2026 YTD | 50万终值 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        md.append(
            f"| {r['name_zh']} | {r['is_sharpe']:.2f} / **{r['oos_sharpe']:.2f}** | **{r['full_sharpe']:.2f}** | "
            f"{r['full_cagr_pct']:+.1f}% | {r['full_mdd_pct']:.1f}% | {r['bear_2018_pct']:+.1f}% | "
            f"{r['bear_2022_pct']:+.1f}% | {r['ytd_2026_pct']:+.1f}% | ¥{r['end_500k_cny']:,.0f} |"
        )
    REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    REPORT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n[DONE] Saved {OUT_JSON} & {REPORT_MD} ({payload['elapsed_sec']}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
