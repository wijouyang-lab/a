#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A-Share Institutional Performance Attribution, Underwater Drawdown & Risk Tearsheet Builder.

Read-only on production CSVs. Generates dashboard/data/attribution_cn.json for performance.html:
  - Monthly Returns Heatmap (A16_POLICY_THERM, A16_THERM_CN, A_POLICY_ETF, 510300.SH)
  - Underwater Drawdown Curves (aligned across strategies & CSI 300 ETF)
  - Per-Position Stop-Cushion & Risk Exposure Table (with T+1 / limit-pct metadata)
  - Legacy Trade/Review History Archive Summary (preserves existing trade_history.csv stats)
"""
from __future__ import annotations

import json
import math
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_universe as au

BJ_TZ = timezone(timedelta(hours=8))
START_NAV = 500000.0


def _monthly_returns(nav_points: List[dict]) -> Dict[str, float]:
    if not nav_points:
        return {}
    by_m: Dict[str, float] = {}
    for pt in nav_points:
        d = str(pt.get("date") or "")
        v = float(pt.get("nav") or 0.0)
        if len(d) >= 7 and v > 0:
            by_m[d[:7]] = v
    out: Dict[str, float] = {}
    prev = START_NAV
    for ym in sorted(by_m.keys()):
        cur = by_m[ym]
        out[ym] = round((cur / prev - 1.0) * 100.0, 2) if prev > 0 else 0.0
        prev = cur
    return out


def _underwater(nav_points: List[dict]) -> List[dict]:
    out = []
    peak = START_NAV
    for pt in nav_points:
        d = str(pt.get("date") or "")
        v = float(pt.get("nav") or 0.0)
        if not d or v <= 0:
            continue
        peak = max(peak, v)
        out.append({"date": d, "dd_pct": round((v / peak - 1.0) * 100.0, 2), "nav": round(v, 2)})
    return out


def _legacy_summary(root: Path) -> dict:
    p = root / "trade_history.csv"
    if not p.exists():
        return {"rows": 0}
    try:
        df = pd.read_csv(p)
        dates = df["Date"].dropna().astype(str) if "Date" in df.columns else pd.Series(dtype=str)
        tags = df["Tag"].value_counts().head(5).to_dict() if "Tag" in df.columns else {}
        return {
            "rows": int(len(df)),
            "date_min": str(dates.min()) if len(dates) else None,
            "date_max": str(dates.max()) if len(dates) else None,
            "top_tags": {str(k): int(v) for k, v in tags.items()},
        }
    except Exception:
        return {"rows": 0}


def _quantstats_metrics(bt_pts: List[dict], reg_row: Optional[dict] = None) -> dict:
    """Compute QuantStats-style institutional risk & tail metrics from 9.2Y monthly NAV series."""
    if not bt_pts or len(bt_pts) < 6:
        return {}
    navs = np.array([float(p.get("nav") or 0.0) for p in bt_pts if float(p.get("nav") or 0.0) > 0], dtype=float)
    if len(navs) < 6:
        return {}
    mrets = np.diff(navs) / navs[:-1]
    win_m = float((mrets > 0).mean() * 100.0)
    pos_sum = float(mrets[mrets > 0].sum())
    neg_sum = float(abs(mrets[mrets < 0].sum()))
    pf = round(pos_sum / max(neg_sum, 1e-6), 2)
    q05 = float(np.percentile(mrets, 5))
    q95 = float(np.percentile(mrets, 95))
    cvar_arr = mrets[mrets <= q05]
    cvar05 = float(cvar_arr.mean()) if len(cvar_arr) else q05
    tail_ratio = round(abs(q95) / max(abs(q05), 1e-6), 2)
    peaks = np.maximum.accumulate(navs)
    uw_streak = 0
    max_uw_m = 0
    for v, pk in zip(navs, peaks):
        if v < pk * 0.9999:
            uw_streak += 1
            max_uw_m = max(max_uw_m, uw_streak)
        else:
            uw_streak = 0
    r = reg_row or {}
    return {
        "cagr_pct": r.get("cagr_pct"),
        "sharpe": r.get("backtest_sharpe"),
        "mdd_pct": round(float(r.get("backtest_mdd", 0.0)) * 100.0, 2) if r.get("backtest_mdd") is not None else round(float((navs / peaks - 1.0).min()) * 100.0, 2),
        "calmar": r.get("calmar"),
        "win_month_pct": round(win_m, 1),
        "profit_factor": pf,
        "monthly_var95_pct": round(q05 * 100.0, 2),
        "monthly_cvar95_pct": round(cvar05 * 100.0, 2),
        "tail_ratio": tail_ratio,
        "best_month_pct": round(float(mrets.max()) * 100.0, 2),
        "worst_month_pct": round(float(mrets.min()) * 100.0, 2),
        "max_underwater_months": int(max_uw_m),
    }


def _crisis_stress_tests(series_by_id: Dict[str, List[dict]]) -> List[dict]:
    """Evaluate 5 major historical China/Global crisis episodes across strategies vs CSI 300."""
    crises = [
        ("2018 贸易战熊市", "2017-12", "2018-12"),
        ("2020 新冠疫情冲击", "2019-12", "2020-03"),
        ("2022 全球加息熊市", "2021-12", "2022-10"),
        ("2023-24 A股微盘与阴跌", "2023-04", "2024-01"),
        ("2026 黄金闪崩与A股调整", "2025-12", "2026-12"),
    ]
    out = []
    for title, ym_start, ym_end in crises:
        row: dict = {"crisis": title, "window": f"{ym_start} → {ym_end}", "returns_pct": {}}
        for sid, pts in series_by_id.items():
            if not pts:
                continue
            by_ym = {str(p.get("date") or "")[:7]: float(p.get("nav") or 0.0) for p in pts if p.get("date")}
            yms = sorted(by_ym.keys())
            s_ym = next((y for y in reversed(yms) if y <= ym_start), None)
            e_ym = next((y for y in reversed(yms) if y <= ym_end), None)
            if s_ym and e_ym and by_ym.get(s_ym, 0) > 0 and by_ym.get(e_ym, 0) > 0:
                row["returns_pct"][sid] = round((by_ym[e_ym] / by_ym[s_ym] - 1.0) * 100.0, 2)
        if row["returns_pct"]:
            out.append(row)
    return out


def build_attribution(root: Path = ROOT, out_path: Optional[Path] = None) -> dict:
    dash_p = root / "dashboard" / "data" / "a_strategy.json"
    race_p = root / "dashboard" / "data" / "shadow_race_cn.json"
    pos_p = root / "a_ledger_positions.csv"
    target = out_path or (root / "dashboard" / "data" / "attribution_cn.json")

    dash = json.loads(dash_p.read_text(encoding="utf-8")) if dash_p.exists() else {}
    race = json.loads(race_p.read_text(encoding="utf-8")) if race_p.exists() else {}

    by_id = {s["id"]: s for s in race.get("strategies", []) if isinstance(s, dict) and s.get("id")}
    bench = race.get("benchmark") or {}
    asof_str = str(race.get("asof_date") or (dash.get("signals") or {}).get("asof_date") or date.today().isoformat())
    try:
        asof_d = date.fromisoformat(asof_str[:10])
    except Exception:
        asof_d = date.today()

    tracked = ["A20_STK_ALLWEATHER_55", "A19_GLB6_M2_APEX", "A18_GLB_SOFT_ERC", "A16_POLICY_THERM"]
    monthly_series = {sid: _monthly_returns((by_id.get(sid) or {}).get("nav_points") or []) for sid in tracked}
    monthly_series["CSI300"] = _monthly_returns(bench.get("nav_points") or [])
    all_months = sorted({ym for mp in monthly_series.values() for ym in mp.keys()})

    underwater = {
        "A20_STK_ALLWEATHER_55": _underwater((by_id.get("A20_STK_ALLWEATHER_55") or {}).get("nav_points") or []),
        "A19_GLB6_M2_APEX": _underwater((by_id.get("A19_GLB6_M2_APEX") or {}).get("nav_points") or []),
        "A18_GLB_SOFT_ERC": _underwater((by_id.get("A18_GLB_SOFT_ERC") or {}).get("nav_points") or []),
        "A16_POLICY_THERM": _underwater((by_id.get("A16_POLICY_THERM") or {}).get("nav_points") or []),
        "CSI300": _underwater(bench.get("nav_points") or []),
    }

    positions_risk: List[dict] = []
    if pos_p.exists():
        try:
            pdf = pd.read_csv(pos_p)
            if len(pdf):
                op = pdf[pdf["status"].astype(str).str.upper() == "OPEN"] if "status" in pdf.columns else pdf
                for _, r in op.iterrows():
                    tk = str(r.get("ticker") or "").strip().upper()
                    if not tk:
                        continue
                    is_etf = au.is_etf(tk)
                    ep = float(r.get("entry_price") or 0.0)
                    lp = float(r.get("last_price") or ep)
                    sp = float(r.get("stop_price") or 0.0)
                    sh = int(float(r.get("shares") or 0))
                    mv = float(r.get("market_value") or (sh * lp))
                    pnl = float(r.get("unrealized_pnl") or 0.0)
                    wt = float(r.get("weight_pct") or 0.0)
                    ed_str = str(r.get("entry_date") or "")[:10]
                    try:
                        hold_days = max(0, (asof_d - date.fromisoformat(ed_str)).days)
                    except Exception:
                        hold_days = 0
                    cushion = round((lp / sp - 1.0) * 100.0, 2) if (sp > 0 and lp > 0) else None
                    positions_risk.append({
                        "ticker": tk,
                        "name": str(r.get("name") or au.get_asset_name(tk)),
                        "industry": str(r.get("industry") or ""),
                        "is_etf": is_etf,
                        "shares": sh,
                        "weight_pct": round(wt, 2),
                        "entry_price": round(ep, 3),
                        "last_price": round(lp, 3),
                        "stop_price": round(sp, 3) if sp > 0 else None,
                        "stop_cushion_pct": cushion,
                        "limit_pct": int(au.get_limit_pct(tk) * 100),
                        "market_value": round(mv, 2),
                        "unrealized_pnl": round(pnl, 2),
                        "hold_days": hold_days,
                    })
        except Exception:
            pass

    def _sum_entry(sid: str, obj: dict, mp: Dict[str, float]) -> dict:
        wm = sum(1 for v in mp.values() if v > 0)
        return {
            "id": sid,
            "ytd_return_pct": obj.get("ytd_return_pct"),
            "ytd_sharpe": obj.get("ytd_sharpe"),
            "ytd_mdd_pct": obj.get("ytd_mdd_pct"),
            "win_months": f"{wm}/{len(mp)}" if mp else "-",
        }

    summary = [_sum_entry(sid, by_id.get(sid) or {}, monthly_series[sid]) for sid in tracked]
    summary.append(_sum_entry("CSI300", bench, monthly_series["CSI300"]))

    # QuantStats-style 9.2Y tearsheet & 5-Crisis Stress Tests
    reg_p = root / "strategy_registry.json"
    reg = json.loads(reg_p.read_text(encoding="utf-8")) if reg_p.exists() else {}
    reg_by_id = {x["id"]: x for x in (reg.get("strategy_archive") or []) if isinstance(x, dict) and x.get("id")}
    bt_bench_pts = (race.get("bt_benchmark") or {}).get("nav_points") or []
    stress_ids = ["A20_STK_ALLWEATHER_55", "A19_GLB6_M2_APEX", "A18_GLB_SOFT_ERC", "A16_POLICY_THERM"]
    bt_map: Dict[str, List[dict]] = {
        sid: (by_id.get(sid) or {}).get("bt_nav_points") or [] for sid in stress_ids
    }
    bt_map["CSI300"] = bt_bench_pts
    crisis_tests = _crisis_stress_tests(bt_map)
    risk_tearsheet = []
    for sid in stress_ids + ["CSI300"]:
        m_row = _quantstats_metrics(bt_map.get(sid) or [], reg_by_id.get(sid))
        if m_row:
            m_row["id"] = sid
            risk_tearsheet.append(m_row)

    payload = {
        "schema_version": "cn_attribution.v2",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": asof_str,
        "regime": dash.get("regime") or "UNKNOWN",
        "months": all_months,
        "monthly_returns_pct": monthly_series,
        "summary": summary,
        "underwater_curves": underwater,
        "positions_risk": positions_risk,
        "crisis_stress_tests": crisis_tests,
        "risk_tearsheet": risk_tearsheet,
        "legacy_archive": _legacy_summary(root),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Attribution] Exported {target.name} ({len(all_months)} months, {len(positions_risk)} positions)")
    return payload


if __name__ == "__main__":
    build_attribution(ROOT)
