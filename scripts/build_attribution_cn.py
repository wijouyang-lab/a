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
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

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

    tracked = ["A19_GLB6_M2_APEX", "A18_GLB_SOFT_ERC", "A20_STK_ALLWEATHER_55", "A16_POLICY_THERM"]
    monthly_series = {sid: _monthly_returns((by_id.get(sid) or {}).get("nav_points") or []) for sid in tracked}
    monthly_series["CSI300"] = _monthly_returns(bench.get("nav_points") or [])
    all_months = sorted({ym for mp in monthly_series.values() for ym in mp.keys()})

    underwater = {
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

    payload = {
        "schema_version": "cn_attribution.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": asof_str,
        "regime": dash.get("regime") or "UNKNOWN",
        "months": all_months,
        "monthly_returns_pct": monthly_series,
        "summary": summary,
        "underwater_curves": underwater,
        "positions_risk": positions_risk,
        "legacy_archive": _legacy_summary(root),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Attribution] Exported {target.name} ({len(all_months)} months, {len(positions_risk)} positions)")
    return payload


if __name__ == "__main__":
    build_attribution(ROOT)
