#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A-Share Automated Weekly Quant & Policy Health Digest -> dashboard/data/weekly_digest_cn.json."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
BJ_TZ = timezone(timedelta(hours=8))
PROMOTION_MIN_DAYS = 90


def build_weekly_digest(root: Path = ROOT, out_path: Optional[Path] = None) -> dict:
    dash_p = root / "dashboard" / "data" / "a_strategy.json"
    race_p = root / "dashboard" / "data" / "shadow_race_cn.json"
    pol_p = root / "dashboard" / "data" / "policy_signal.json"
    target = out_path or (root / "dashboard" / "data" / "weekly_digest_cn.json")

    dash = json.loads(dash_p.read_text(encoding="utf-8")) if dash_p.exists() else {}
    race = json.loads(race_p.read_text(encoding="utf-8")) if race_p.exists() else {}
    pol = json.loads(pol_p.read_text(encoding="utf-8")) if pol_p.exists() else {}

    by_id = {s["id"]: s for s in race.get("strategies", []) if isinstance(s, dict) and s.get("id")}
    bench = race.get("benchmark") or {}
    active_id = str((dash.get("strategy") or {}).get("id") or "A20_STK_ALLWEATHER_55")
    active_s = by_id.get(active_id) or {}
    pure_s = by_id.get("A16_THERM_CN") or {}
    etf_s = by_id.get("A_POLICY_ETF") or {}

    asof = str(race.get("asof_date") or (dash.get("signals") or {}).get("asof_date") or date.today().isoformat())
    eff = str((dash.get("strategy") or {}).get("effective_date") or asof)
    try:
        days_obs = max(1, (date.fromisoformat(asof[:10]) - date.fromisoformat(eff[:10])).days + 1)
    except Exception:
        days_obs = 1

    act_ytd = active_s.get("ytd_return_pct")
    pure_ytd = pure_s.get("ytd_return_pct")
    bench_ytd = bench.get("ytd_return_pct")
    alpha_vs_bench = round(float(act_ytd) - float(bench_ytd), 2) if (act_ytd is not None and bench_ytd is not None) else None
    policy_edge = round(float(act_ytd) - float(pure_ytd), 2) if (act_ytd is not None and pure_ytd is not None) else None

    th = (dash.get("signals") or {}).get("thermometer") or {}
    th_score = th.get("score_100")
    pol_score = pol.get("policy_pulse_score") or th.get("policy_pulse_score")
    pol_stance = pol.get("stance_zh") or "政策中性"
    regime = str(dash.get("regime") or "UNKNOWN")

    headline = f"截至 {asof}，A股主策略 {active_id} 处于 {regime} 状态"
    if th_score is not None:
        headline += f"（6因子温度计 {th_score}/100，政策脉冲 {pol_score}/100 · {pol_stance}）"
    if act_ytd is not None and alpha_vs_bench is not None:
        headline += f"，年内收益 {act_ytd:+.2f}%（相对沪深300 {alpha_vs_bench:+.2f}%）。"
    if policy_edge is not None:
        headline += f" 政策倾斜 vs 纯量化对照 {policy_edge:+.2f}%；已实盘观察 {days_obs}/{PROMOTION_MIN_DAYS} 天。"

    payload = {
        "schema_version": "cn_weekly_digest.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": asof,
        "regime": regime,
        "thermometer_score_100": th_score,
        "policy_pulse_score": pol_score,
        "policy_stance_zh": pol_stance,
        "headline_zh": headline,
        "standings": {
            "active_id": active_id,
            "active_ytd_pct": act_ytd,
            "pure_quant_ytd_pct": pure_ytd,
            "policy_etf_ytd_pct": etf_s.get("ytd_return_pct"),
            "csi300_ytd_pct": bench_ytd,
            "alpha_vs_csi300_pct": alpha_vs_bench,
            "policy_alpha_edge_pct": policy_edge,
        },
        "observation": {
            "inception_date": eff,
            "days_observed": days_obs,
            "min_days_required": PROMOTION_MIN_DAYS,
        },
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print("[Weekly Digest CN]", headline)
    return payload


if __name__ == "__main__":
    build_weekly_digest(ROOT)
