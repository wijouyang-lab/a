#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pure-NumPy A-Share Portfolio Euler Risk Decomposition, VaR/CVaR, CSI300 Beta & Almgren-Chriss Liquidity Impact.

100% local, zero API keys, zero sklearn/scipy:
  - 60D realized annualized portfolio volatility (%)
  - Historical 95% 1-day VaR & CVaR (% and CNY)
  - Causal 60D Portfolio Beta to CSI 300 ETF (`510300.SH`)
  - Exact Euler Marginal & Percentage Risk Contribution per holding (sum = 100%)
  - High-correlation pair scanner (`60D corr >= 0.75`)
  - Almgren-Chriss ADV20 market impact (bps) & institutional capacity (¥万) per holding
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PRICE_CSV = ROOT / "quant_price_history_cn.csv"
BENCH_TICKER = "510300.SH"


def analyze_cn_portfolio_risk(
    target_weights: Dict[str, float],
    equity_cny: float = 500000.0,
    lookback_days: int = 60,
    price_csv: Path = DEFAULT_PRICE_CSV,
    name_map: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Compute Euler risk decomposition, 95% VaR/CVaR, CSI300 Beta & ADV20 liquidity impact."""
    name_map = name_map or {}
    clean_w = {
        str(k).strip().upper(): float(v)
        for k, v in (target_weights or {}).items()
        if isinstance(v, (int, float)) and math.isfinite(float(v)) and float(v) > 1e-6
    }
    if not clean_w or not price_csv.exists():
        return {"error": "insufficient weights or price history"}

    need_tks = sorted(set(clean_w.keys()) | {BENCH_TICKER})
    df = pd.read_csv(price_csv, dtype={"date": str, "ticker": str})
    df["ticker"] = df["ticker"].astype(str).str.upper().str.strip()
    df = df[df["ticker"].isin(need_tks)].copy()
    for col in ("close", "adj_close", "amount"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = np.nan
    df["adj_close"] = df["adj_close"].fillna(df["close"])
    piv = df.dropna(subset=["date", "ticker", "adj_close"]).pivot_table(
        index="date", columns="ticker", values="adj_close", aggfunc="last"
    ).sort_index().ffill()
    amt_piv = df.pivot_table(index="date", columns="ticker", values="amount", aggfunc="last").sort_index().fillna(0.0)

    rets = piv.pct_change().dropna(how="all").tail(max(20, int(lookback_days)))
    present = [t for t in clean_w if t in rets.columns and rets[t].dropna().shape[0] >= 20]
    if not present:
        return {"error": "no holdings with >=20d price history"}

    sub = rets[present].fillna(0.0)
    w_vec = np.array([clean_w[t] for t in present], dtype=float)
    port_r = sub.values @ w_vec

    cov_d = np.cov(sub.values.T) if len(present) > 1 else np.array([[float(np.var(sub.values, ddof=1))]])
    if cov_d.ndim == 0:
        cov_d = np.array([[float(cov_d)]])
    cov_ann = cov_d * 242.0
    port_var_ann = max(float(w_vec @ cov_ann @ w_vec), 1e-12)
    port_vol_ann = math.sqrt(port_var_ann)

    mcr = (cov_ann @ w_vec) / port_vol_ann
    rc_abs = w_vec * mcr
    rc_pct = (rc_abs / max(float(np.sum(rc_abs)), 1e-12)) * 100.0

    q05 = float(np.percentile(port_r, 5))
    tail = port_r[port_r <= q05]
    cvar05 = float(tail.mean()) if len(tail) else q05

    beta_csi300: Optional[float] = None
    if BENCH_TICKER in rets.columns:
        br = rets[BENCH_TICKER].reindex(sub.index).fillna(0.0).values
        v_b = float(np.var(br, ddof=1))
        if v_b > 1e-12:
            beta_csi300 = round(float(np.cov(port_r, br)[0, 1] / v_b), 3)

    high_corr_pairs: List[Dict[str, Any]] = []
    if len(present) >= 2:
        cm = np.corrcoef(sub.values.T)
        for i in range(len(present)):
            for j in range(i + 1, len(present)):
                c = float(cm[i, j])
                if math.isfinite(c) and c >= 0.75:
                    high_corr_pairs.append({
                        "pair": f"{name_map.get(present[i], present[i])}-{name_map.get(present[j], present[j])}",
                        "tickers": f"{present[i]}/{present[j]}",
                        "corr_60d": round(c, 3),
                        "combined_weight_pct": round((w_vec[i] + w_vec[j]) * 100.0, 2),
                    })
        high_corr_pairs.sort(key=lambda x: -x["corr_60d"])

    # Almgren-Chriss impact & ADV20 capacity per holding:
    # impact_bps ~= 0.1 * sigma_daily * sqrt(order_cny / adv20_cny) * 10000
    adv20 = amt_piv.tail(20).mean() if not amt_piv.empty else pd.Series(dtype=float)
    euler_rows: List[Dict[str, Any]] = []
    cap_limits_wan: List[float] = []
    for idx, tk in enumerate(present):
        vol_ann = math.sqrt(max(float(cov_ann[idx, idx]), 0.0))
        vol_day = vol_ann / math.sqrt(242.0)
        order_cny = float(w_vec[idx]) * float(equity_cny)
        adv_cny = float(adv20.get(tk, 0.0)) if tk in adv20.index else 0.0
        # Fallback: if amount column was 0 (e.g. Yahoo-seeded ETF), assume conservative ¥50M ADV
        adv_eff = adv_cny if adv_cny > 1e5 else 5e7
        part = order_cny / adv_eff
        impact_bps = round(max(1.0, 0.15 * vol_day * math.sqrt(max(part, 1e-8)) * 10000.0), 2)
        # Max strategy capacity at 2% ADV20 participation for this position
        max_cap_wan = round((0.02 * adv_eff / max(float(w_vec[idx]), 1e-4)) / 1e4, 0)
        cap_limits_wan.append(max_cap_wan)
        euler_rows.append({
            "ticker": tk,
            "name": name_map.get(tk, tk),
            "weight_pct": round(float(w_vec[idx]) * 100.0, 2),
            "risk_contrib_pct": round(float(rc_pct[idx]), 2),
            "asset_vol_ann_pct": round(vol_ann * 100.0, 2),
            "adv20_yi": round(adv_eff / 1e8, 2),
            "impact_bps": impact_bps,
        })
    euler_rows.sort(key=lambda x: -x["risk_contrib_pct"])

    return {
        "schema": "cn_portfolio_risk_analysis.v1",
        "lookback_days": int(len(sub)),
        "equity_cny": round(float(equity_cny), 2),
        "gross_exposure_pct": round(float(np.sum(w_vec)) * 100.0, 2),
        "ann_vol_pct": round(port_vol_ann * 100.0, 2),
        "var_95_1d_pct": round(q05 * 100.0, 3),
        "var_95_1d_cny": round(q05 * float(equity_cny), 2),
        "cvar_95_1d_pct": round(cvar05 * 100.0, 3),
        "cvar_95_1d_cny": round(cvar05 * float(equity_cny), 2),
        "beta_csi300": beta_csi300,
        "est_capacity_wan": int(min(cap_limits_wan)) if cap_limits_wan else 0,
        "high_corr_pairs": high_corr_pairs[:8],
        "euler_breakdown": euler_rows,
    }
