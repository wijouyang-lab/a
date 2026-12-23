#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rolling A-Share Factor IC & Decay Auditor (`factor_ic_audit_cn.py`).

Pure NumPy/Pandas (zero scipy) Spearman Rank IC auditor over local A-share stock universe:
  - Evaluates 4 core alpha factors strictly out-of-sample (20-trading-day forward return):
      1. MOM_60D        : 60-day price momentum
      2. LOW_VOL_60D    : 60-day inverse realized volatility
      3. REV_20D        : 20-day short-term reversal (A-share native mean reversion)
      4. PIT_QUALITY_ROE: Strictly Point-in-Time (`notice_date <= d`) ROE + YoY profit surprise
  - Computes Full-Sample Mean IC, IC-IR, Recent 60D Rolling IC, Recent 252D IC, and Decay Status.
  - Writes `dashboard/data/factor_ic_cn.json` for `performance.html` and `ci_health_doctor_cn.py`.
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_universe as au

PRICE_FILE = ROOT / "quant_price_history_cn.csv"
HIST_10Y_FILE = ROOT / "data" / "cn_history_10y.csv.gz"
PIT_FUND_FILE = ROOT / "data" / "cn_fundamentals_pit.csv.gz"
OUT_FILE = ROOT / "dashboard" / "data" / "factor_ic_cn.json"
BJ_TZ = timezone(timedelta(hours=8))


def _spearman_corr(x: np.ndarray, y: np.ndarray) -> Optional[float]:
    mask = np.isfinite(x) & np.isfinite(y)
    if int(mask.sum()) < 10:
        return None
    rx = pd.Series(x[mask]).rank(method="average").values
    ry = pd.Series(y[mask]).rank(method="average").values
    sx = float(np.std(rx))
    sy = float(np.std(ry))
    if sx < 1e-12 or sy < 1e-12:
        return None
    c = float(np.corrcoef(rx, ry)[0, 1])
    return c if math.isfinite(c) else None


def _load_stock_close_matrix(root: Path) -> pd.DataFrame:
    frames = []
    for p in (root / "data" / "cn_history_10y.csv.gz", root / "quant_price_history_cn.csv"):
        if p.exists():
            try:
                frames.append(pd.read_csv(p, usecols=["date", "ticker", "close", "adj_close"], dtype={"date": str, "ticker": str}))
            except Exception:
                try:
                    d = pd.read_csv(p, dtype={"date": str, "ticker": str})
                    frames.append(d[["date", "ticker", "close"]])
                except Exception:
                    pass
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df["ticker"] = df["ticker"].astype(str).str.upper().str.strip()
    df = df[~df["ticker"].isin(au.ALL_ETF_CODES)].copy()
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    if "adj_close" in df.columns:
        df["adj_close"] = pd.to_numeric(df["adj_close"], errors="coerce").fillna(df["close"])
    else:
        df["adj_close"] = df["close"]
    df = df.dropna(subset=["date", "ticker", "adj_close"]).drop_duplicates(subset=["date", "ticker"], keep="last")
    return df.pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()


def _build_pit_roe_panel(root: Path, dates: List[str], tickers: List[str]) -> pd.DataFrame:
    pit_p = root / "data" / "cn_fundamentals_pit.csv.gz"
    if not pit_p.exists() or not dates:
        return pd.DataFrame(index=dates, columns=tickers, dtype=float)
    try:
        f = pd.read_csv(pit_p, dtype={"ticker": str, "notice_date": str})
        f["ticker"] = f["ticker"].str.upper().str.strip()
        f = f[f["ticker"].isin(tickers)].copy()
        f["roe"] = pd.to_numeric(f.get("roe"), errors="coerce")
        f["np_yoy"] = pd.to_numeric(f.get("np_yoy"), errors="coerce").clip(-100, 300)
        f["score"] = f["roe"].fillna(0.0) * 0.7 + f["np_yoy"].fillna(0.0) * 0.08
        f = f.dropna(subset=["notice_date", "score"]).sort_values(["ticker", "notice_date"])
        # Strict PIT pivot on notice_date, forward-filled ONLY forward in time!
        piv = f.pivot_table(index="notice_date", columns="ticker", values="score", aggfunc="last").sort_index()
        full_idx = sorted(set(piv.index.astype(str)) | set(dates))
        piv = piv.reindex(full_idx).ffill().reindex(dates)
        return piv.reindex(columns=tickers)
    except Exception:
        return pd.DataFrame(index=dates, columns=tickers, dtype=float)


def run_factor_ic_audit(root: Path = ROOT, out_path: Optional[Path] = None) -> Dict[str, Any]:
    target = out_path or (root / "dashboard" / "data" / "factor_ic_cn.json")
    px = _load_stock_close_matrix(root)
    if px.empty or len(px) < 100:
        payload = {"schema_version": "cn_factor_ic.v1", "factors": [], "error": "insufficient stock price history"}
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return payload

    # Use last ~520 sessions (~2 years) sampled every 5 sessions for fast, clean rolling IC
    px = px.tail(600)
    rets = px.pct_change()
    fwd_20 = px.shift(-20) / px - 1.0  # lookahead-ok: evaluation target label only (never traded!)

    f_mom60 = px / px.shift(60) - 1.0
    f_lowvol = -rets.rolling(60, min_periods=30).std()
    f_rev20 = -(px / px.shift(20) - 1.0)
    f_pit_q = _build_pit_roe_panel(root, list(px.index.astype(str)), list(px.columns))

    factor_defs = [
        ("LOW_VOL_60D", "60日低波防御因子", f_lowvol),
        ("PIT_QUALITY_ROE", "PIT财报质量与业绩增速 (notice_date)", f_pit_q),
        ("REV_20D", "20日短期均值回归 (A股反转)", f_rev20),
        ("MOM_60D", "60日中期趋势动量", f_mom60),
    ]

    valid_dates = list(px.index.astype(str))[65:-20]
    sample_dates = valid_dates[::5]

    rows: List[dict] = []
    for fid, label, mat in factor_defs:
        ics: List[tuple[str, float]] = []
        for d in sample_dates:
            if d not in mat.index or d not in fwd_20.index:
                continue
            ic = _spearman_corr(mat.loc[d].values.astype(float), fwd_20.loc[d].values.astype(float))
            if ic is not None:
                ics.append((d, ic))
        if not ics:
            continue
        vals = np.array([v for _, v in ics], dtype=float)
        mean_ic = float(vals.mean())
        std_ic = float(vals.std(ddof=1)) if len(vals) > 1 else 0.0
        ic_ir = (mean_ic / std_ic) if std_ic > 1e-6 else 0.0
        rec_60 = float(vals[-min(12, len(vals)):].mean())   # ~60 trading days (12 x 5d)
        rec_252 = float(vals[-min(50, len(vals)):].mean())  # ~252 trading days
        pos_ratio = float((vals > 0).mean()) * 100.0

        if rec_60 >= 0.02 and mean_ic >= 0.01:
            status = "健康有效"
        elif rec_60 <= -0.04 and mean_ic > 0.01:
            status = "近期衰减预警"
        elif abs(mean_ic) < 0.01 and abs(rec_60) < 0.02:
            status = "中性微弱"
        elif rec_60 < -0.02:
            status = "阶段性反转/承压"
        else:
            status = "温和有效"

        rows.append({
            "id": fid,
            "name": label,
            "samples": len(ics),
            "ic_mean": round(mean_ic, 4),
            "ic_ir": round(ic_ir, 3),
            "ic_60d": round(rec_60, 4),
            "ic_252d": round(rec_252, 4),
            "positive_pct": round(pos_ratio, 1),
            "status": status,
        })

    rows.sort(key=lambda r: -r["ic_mean"])
    payload = {
        "schema_version": "cn_factor_ic.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": str(px.index[-1]),
        "horizon_days": 20,
        "universe_stocks": int(px.shape[1]),
        "factors": rows,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


if __name__ == "__main__":
    out = run_factor_ic_audit()
    print(f"[Factor IC Audit CN] stocks={out.get('universe_stocks')}, factors={len(out.get('factors', []))}")
    for r in out.get("factors", []):
        print(f"  {r['id']:16s} IC={r['ic_mean']:+.4f} IR={r['ic_ir']:+.3f} 60D={r['ic_60d']:+.4f} [{r['status']}]")
