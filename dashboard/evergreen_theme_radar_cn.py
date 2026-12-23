#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-Hardcoded Evergreen Super-Theme Radar (`evergreen_theme_radar_cn.py`).

Dynamically detects China A-share leading super-themes purely from cross-sectional
market structure — ZERO hardcoded theme/concept keyword lists!
Inputs:
  - `dashboard/data/macro_cn.json` (`all_sectors` 31 Shenwan L1 industries + `sector_etfs`)
Scoring formula (cross-sectional percentile ranks 0..100 across all 31 industries):
  - Momentum Score  (40%): 0.45*rank(5D) + 0.35*rank(10D) + 0.20*rank(60D)
  - Liquidity Surge (30%): 0.55*rank(main_flow_yi) + 0.45*rank(turnover_pct)
  - Breadth & Limit (30%): 0.70*rank(breadth_pct) + 0.30*limit_up_bonus(leader_chg >= 9.5%)
Classifies every industry into:
  - 🔥 超级主线 (Evergreen Super-Theme, Top 5 & score >= 62)
  - ⚡ 活跃扩散 (Active Diffusion, score >= 52)
  - ❄️ 退潮/冷门 (Cooling / Out-of-Favor, Bottom 5)

Writes `dashboard/data/evergreen_themes_cn.json`.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
MACRO_FILE = ROOT / "dashboard" / "data" / "macro_cn.json"
OUT_FILE = ROOT / "dashboard" / "data" / "evergreen_themes_cn.json"
BJ_TZ = timezone(timedelta(hours=8))


def _pct_rank_map(items: List[dict], key: str) -> Dict[int, float]:
    vals = [(i, items[i].get(key)) for i in range(len(items)) if items[i].get(key) is not None]
    if len(vals) < 2:
        return {}
    vals.sort(key=lambda x: float(x[1]))
    denom = max(1, len(vals) - 1)
    return {idx: (rank / denom) * 100.0 for rank, (idx, _) in enumerate(vals)}


def build_evergreen_theme_radar(
    macro_data: Optional[dict] = None,
    out_path: Optional[Path] = OUT_FILE,
) -> Dict[str, Any]:
    if macro_data is None and MACRO_FILE.exists():
        try:
            macro_data = json.loads(MACRO_FILE.read_text(encoding="utf-8"))
        except Exception:
            macro_data = {}
    macro_data = macro_data or {}
    secs = ((macro_data.get("all_sectors") or {}).get("sectors")) or []
    if not secs:
        payload = {"schema_version": "cn_evergreen_themes.v1", "super_themes": [], "cooling_themes": [], "all_ranked": []}
        if out_path is not None:
            out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return payload

    r_5d = _pct_rank_map(secs, "chg_5d")
    r_10d = _pct_rank_map(secs, "chg_10d")
    r_60d = _pct_rank_map(secs, "chg_60d")
    r_1d = _pct_rank_map(secs, "chg_1d")
    r_flow = _pct_rank_map(secs, "main_flow_yi")
    r_turn = _pct_rank_map(secs, "turnover_pct")
    r_brd = _pct_rank_map(secs, "breadth_pct")

    ranked: List[dict] = []
    for i, s in enumerate(secs):
        mom = 0.45 * r_5d.get(i, r_1d.get(i, 50.0)) + 0.35 * r_10d.get(i, r_1d.get(i, 50.0)) + 0.20 * r_60d.get(i, 50.0)
        liq = 0.55 * r_flow.get(i, 50.0) + 0.45 * r_turn.get(i, 50.0)
        l_chg = float(s.get("leader_chg") or 0.0)
        lim_bonus = 100.0 if l_chg >= 9.8 else (75.0 if l_chg >= 6.0 else (40.0 if l_chg >= 2.0 else 15.0))
        brd = 0.70 * r_brd.get(i, 50.0) + 0.30 * lim_bonus
        total_sc = round(0.40 * mom + 0.30 * liq + 0.30 * brd, 1)

        ranked.append({
            "code": s.get("code"),
            "name": s.get("name"),
            "group": s.get("group"),
            "radar_score": total_sc,
            "momentum_score": round(mom, 1),
            "liquidity_score": round(liq, 1),
            "breadth_score": round(brd, 1),
            "chg_1d": s.get("chg_1d"),
            "chg_5d": s.get("chg_5d"),
            "chg_60d": s.get("chg_60d"),
            "main_flow_yi": s.get("main_flow_yi"),
            "breadth_pct": s.get("breadth_pct"),
            "turnover_pct": s.get("turnover_pct"),
            "leader_name": s.get("leader_name"),
            "leader_chg": s.get("leader_chg"),
            "has_limit_up_leader": l_chg >= 9.8,
        })

    ranked.sort(key=lambda x: -x["radar_score"])
    for idx, r in enumerate(ranked):
        if idx < 5 and r["radar_score"] >= 58.0:
            r["stage"] = "🔥 超级主线"
        elif r["radar_score"] >= 50.0:
            r["stage"] = "⚡ 活跃扩散"
        elif idx >= len(ranked) - 5:
            r["stage"] = "❄️ 退潮冷门"
        else:
            r["stage"] = "➖ 轮动震荡"

    payload = {
        "schema_version": "cn_evergreen_themes.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": macro_data.get("asof_date"),
        "methodology": "零硬编码纯横截面量化雷达：动量(40%) + 主力资金与换手放大(30%) + 板块广度与涨停龙头(30%)",
        "super_themes": ranked[:5],
        "cooling_themes": ranked[-5:][::-1],
        "all_ranked": ranked,
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


if __name__ == "__main__":
    out = build_evergreen_theme_radar()
    tops = ", ".join(f"{x['name']}({x['radar_score']})" for x in out.get("super_themes") or [])
    print(f"[Evergreen Theme Radar CN] Top 5: {tops}")
