#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-API-Cost External LLM Verdict Importer & ¥500,000 A-Share Multi-Model Shadow Arena.

Usage:
  python ai_pm_cn/import_external_verdict.py --contestant DEEPSEEK_WEB --text '{"mode":...}' --enroll
  python ai_pm_cn/import_external_verdict.py --contestant GEMINI_WEB --file reply.txt --enroll

Strictly isolated shadow sandbox (`dashboard/data/ai_arena_cn.json`):
  - Enforces all 10 hard A-share risk rules (`risk_envelope.py`)
  - Deducts realistic A-share costs (0.05% sell stamp duty on stocks + 0.025% commission + 15bps slippage)
  - NEVER touches `CN-500000-001` production ledger files!
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_paper_ledger as ledger
import a_universe as au
from ai_pm_cn.context_packet_cn import DATA_DIR, PRICE_CSV, build_cn_ai_context_packet
from ai_pm_cn.risk_envelope import (
    AIDecisionProposalCN,
    DEFENSIVE_CN_ETFS,
    evaluate_ai_proposal_cn,
    extract_json_object,
)

ARENA_JSON = DATA_DIR / "ai_arena_cn.json"
BJ_TZ = timezone(timedelta(hours=8))
START_CAP_CNY = 500000.0


def sanitize_contestant_id(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", (name or "EXTERNAL_WEB_AI").strip().upper()).strip("_")
    return (cleaned or "EXTERNAL_WEB_AI")[:32]


def _load_arena(path: Path) -> dict:
    if path.exists():
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("contestants"), dict):
                return d
        except Exception:
            pass
    return {
        "schema_version": "cn_ai_arena.v1",
        "initial_capital_cny": START_CAP_CNY,
        "updated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "contestants": {},
        "leaderboard": [],
    }


def _recompute_leaderboard(arena: dict) -> None:
    rows = []
    for cid, c in (arena.get("contestants") or {}).items():
        nav = float(c.get("nav_cny") or START_CAP_CNY)
        ret = round((nav / START_CAP_CNY - 1.0) * 100.0, 2)
        rows.append({
            "contestant_id": cid,
            "model_label": c.get("model_label") or cid,
            "nav_cny": round(nav, 2),
            "return_pct": ret,
            "entries": int(c.get("entries") or 0),
            "last_asof": c.get("last_asof"),
            "last_mode": c.get("last_mode"),
            "last_confidence": c.get("last_confidence"),
            "last_passed": bool(c.get("last_passed", True)),
            "last_thesis": c.get("last_thesis") or "",
            "top_weights": c.get("top_weights") or [],
        })
    rows.sort(key=lambda r: (-r["return_pct"], -r["entries"]))
    arena["leaderboard"] = rows
    arena["updated_at"] = datetime.now(BJ_TZ).replace(microsecond=0).isoformat()


def sync_baseline_contestant(
    data_dir: Path = DATA_DIR,
    arena_json: Path = ARENA_JSON,
) -> dict:
    """Ensure frozen active strategy baseline (`A_DIVIDEND_DEF`) is always synced on the Arena board."""
    arena = _load_arena(arena_json)
    strat = ledger.load_json(data_dir / "a_strategy.json", default={}) or {}
    port = strat.get("portfolio") or {}
    sid = str((strat.get("strategy") or {}).get("id") or "A_DIVIDEND_DEF")
    # Remove any prior baseline strategy entry when switching primary strategy
    for old_k in [k for k in list((arena.get("contestants") or {}).keys()) if k.startswith("BASELINE_") and k != f"BASELINE_{sid}"]:
        del arena["contestants"][old_k]
    pos = port.get("positions") or []
    nav = float(port.get("equity") or START_CAP_CNY)
    asof = str((strat.get("signals") or {}).get("asof_date") or datetime.now(BJ_TZ).strftime("%Y-%m-%d"))
    arena["contestants"][f"BASELINE_{sid}"] = {
        "model_label": f"🏆 冻结主策略 ({sid})",
        "nav_cny": round(nav, 2),
        "entries": max(1, int(arena["contestants"].get(f"BASELINE_{sid}", {}).get("entries") or 1)),
        "last_asof": asof,
        "last_mode": strat.get("regime") or "ACTIVE",
        "last_confidence": 1.0,
        "last_passed": True,
        "last_thesis": "确定性量化主策略基准（100股整数手 + QDII护栏 + 真实滑点税费）",
        "top_weights": [
            {"ticker": p["ticker"], "name": p.get("name"), "weight_pct": p.get("weight_pct")}
            for p in pos[:5]
        ],
    }
    _recompute_leaderboard(arena)
    arena_json.write_text(json.dumps(arena, indent=2, ensure_ascii=False), encoding="utf-8")
    return arena


def import_and_audit_cn_verdict(
    raw_reply: str,
    contestant_id: str = "DEEPSEEK_WEB",
    data_dir: Path = DATA_DIR,
    price_csv: Path = PRICE_CSV,
    arena_json: Path = ARENA_JSON,
    enroll_arena: bool = False,
) -> Dict[str, Any]:
    """Parse external LLM reply, run 10-rule A-share risk envelope, compute diff & optionally enroll in Arena."""
    cid = sanitize_contestant_id(contestant_id)
    pkt = build_cn_ai_context_packet(data_dir=data_dir, price_csv=price_csv, out_path=None, xray_out_path=None)
    asof = str(pkt.get("asof_date") or "")
    port = pkt.get("portfolio") or {}
    base_w = port.get("baseline_weights") or {"511090.SH": 0.98}
    equity = float(port.get("equity_cny") or START_CAP_CNY)

    parsed = extract_json_object(raw_reply)
    if not isinstance(parsed, dict):
        return {
            "schema": "cn_external_verdict_audit.v1",
            "contestant_id": cid,
            "asof_date": asof,
            "parse_ok": False,
            "error": "未能从文本中提取合法 JSON 对象（支持自动剥离 <think> 与 Markdown 代码块）。",
            "verdict": None,
            "weight_diff": [],
            "enrolled_in_arena": False,
        }

    raw_tw = parsed.get("target_weights")
    tw_clean: Dict[str, float] = {}
    if isinstance(raw_tw, dict):
        for k, v in raw_tw.items():
            try:
                tw_clean[str(k).upper().strip()] = float(v)
            except (TypeError, ValueError):
                pass
    try:
        conf = float(parsed.get("confidence", 0.0))
    except (TypeError, ValueError):
        conf = 0.0

    proposal = AIDecisionProposalCN(
        asof_date=asof,
        mode=str(parsed.get("mode") or "external_web_verdict")[:40],
        target_weights=tw_clean,
        confidence=conf,
        thesis=str(parsed.get("thesis") or "")[:300],
        invalidation=str(parsed.get("invalidation") or "")[:200],
        vetoed_tickers=[str(x).upper().strip() for x in (parsed.get("vetoed_tickers") or []) if x],
        model_id=f"web_chat:{cid.lower()}",
    )

    stock_meta, theme_map = ledger.load_universe_meta(ROOT / "cn_universe.csv")
    name_map = {k: v.get("name", k) for k, v in stock_meta.items()}
    for spec in au.ETF_SPECS:
        name_map[spec.ts_code] = spec.name
    allowed = set(au.ALL_ETF_CODES) | set(stock_meta.keys()) | set(base_w.keys()) | DEFENSIVE_CN_ETFS

    strat_json = ledger.load_json(data_dir / "a_strategy.json", default={}) or {}
    prem_map = {
        str(x.get("ticker") or "").upper(): float(x["premium_pct"])
        for x in (strat_json.get("etf_premiums") or [])
        if x.get("ticker") and x.get("premium_pct") is not None
    }
    price_map = {
        str(p.get("ticker") or "").upper(): float(p["last_price"])
        for p in ((strat_json.get("portfolio") or {}).get("positions") or [])
        if p.get("ticker") and p.get("last_price")
    }
    csi_1d = (pkt.get("macro_and_valuation") or {}).get("csi300_1d_pct")

    verdict = evaluate_ai_proposal_cn(
        proposal=proposal,
        baseline_weights=base_w,
        allowed_universe=allowed,
        sector_map=theme_map,
        etf_set=set(au.ALL_ETF_CODES) | DEFENSIVE_CN_ETFS,
        name_map=name_map,
        price_map=price_map,
        etf_premium_map=prem_map,
        equity_cny=equity,
        csi300_1d_pct=csi_1d,
    )

    all_tks = sorted(set(base_w.keys()) | set(verdict.final_weights.keys()) | set(tw_clean.keys()))
    diff_rows = []
    for tk in all_tks:
        bw = round(float(base_w.get(tk, 0.0)) * 100.0, 2)
        pw = round(float(tw_clean.get(tk, 0.0)) * 100.0, 2)
        fw = round(float(verdict.final_weights.get(tk, 0.0)) * 100.0, 2)
        diff_rows.append({
            "ticker": tk,
            "name": name_map.get(tk, tk),
            "baseline_pct": bw,
            "proposed_pct": pw,
            "final_pct": fw,
            "delta_pct": round(fw - bw, 2),
        })

    arena_standing = None
    if enroll_arena:
        arena = sync_baseline_contestant(data_dir=data_dir, arena_json=arena_json)
        prev = arena["contestants"].get(cid) or {}
        prev_nav = float(prev.get("nav_cny") or START_CAP_CNY)
        # Deduct realistic A-share rebalance cost (~20 bps one-way including stock stamp duty & slippage)
        cost_rate = (verdict.turnover_oneway_pct / 100.0) * 0.0020
        new_nav = round(prev_nav * max(0.0, 1.0 - cost_rate), 2)
        arena["contestants"][cid] = {
            "model_label": f"🤖 {cid} (零API费网页版)",
            "nav_cny": new_nav,
            "entries": int(prev.get("entries") or 0) + 1,
            "last_asof": asof,
            "last_mode": proposal.mode,
            "last_confidence": verdict.confidence,
            "last_passed": verdict.passed,
            "last_thesis": proposal.thesis,
            "top_weights": [
                {"ticker": k, "name": name_map.get(k, k), "weight_pct": round(v * 100.0, 1)}
                for k, v in list(verdict.final_weights.items())[:5]
            ],
        }
        _recompute_leaderboard(arena)
        arena_json.write_text(json.dumps(arena, indent=2, ensure_ascii=False), encoding="utf-8")
        arena_standing = next((r for r in arena["leaderboard"] if r["contestant_id"] == cid), None)

    return {
        "schema": "cn_external_verdict_audit.v1",
        "contestant_id": cid,
        "asof_date": asof,
        "parse_ok": True,
        "proposal": proposal.to_dict(),
        "verdict": verdict.to_dict(),
        "weight_diff": diff_rows,
        "enrolled_in_arena": bool(enroll_arena and arena_standing is not None),
        "arena_standing": arena_standing,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Import & audit zero-API-cost external LLM verdict for A-share shadow arena")
    ap.add_argument("--contestant", default="DEEPSEEK_WEB", help="Contestant ID (e.g. DEEPSEEK_WEB, GEMINI_WEB, CLAUDE_WEB)")
    ap.add_argument("--text", default="", help="Raw LLM reply JSON string")
    ap.add_argument("--file", default="", help="Path to text file containing LLM reply")
    ap.add_argument("--enroll", action="store_true", help="Enroll/update contestant in ¥500,000 Shadow Arena")
    ap.add_argument("--sync-baseline", action="store_true", help="Only sync frozen baseline strategy into arena JSON")
    args = ap.parse_args()

    if args.sync_baseline:
        ar = sync_baseline_contestant()
        print(f"[Arena CN] Synced baseline ({len(ar['leaderboard'])} contestants) -> {ARENA_JSON.name}")
        return 0

    raw = args.text
    if args.file:
        raw = Path(args.file).read_text(encoding="utf-8")
    if not raw.strip():
        print("[ERROR] Provide --text or --file (or --sync-baseline).")
        return 1

    res = import_and_audit_cn_verdict(raw, contestant_id=args.contestant, enroll_arena=args.enroll)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("parse_ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
