#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Strictly Read-Only A-Share Quant & Policy MCP Server (JSON-RPC 2.0 over stdio).

Exposes 13 strictly read-only / sandboxed institutional research & pre-trade tools to ANY MCP client
(Antigravity / Claude Desktop / Cursor / Gemini CLI / custom agents):
  1.  get_cn_portfolio_snapshot           : Live CN-500000-001 equity, positions, stop cushions & active strategy
  2.  get_cn_macro_and_quadrant           : China Macro 4-Quadrant, CSI300 ERP, PE/PB percentiles, Margin & Policy Pulse
  3.  get_sw31_sectors_and_evergreen_radar: All 31 Shenwan L1 sectors + Zero-Hardcoded Evergreen Super-Theme Radar
  4.  xray_cn_holding                     : Deep X-Ray on any A-share holding/ETF (35D history, Euler risk, PIT ROE, premium)
  5.  check_dividend_shield_and_qdii_premiums: Ex-dividend in-transit cash shield + live QDII sister-ETF premium spread
  6.  analyze_cn_portfolio_risk           : Pure-NumPy 60D Euler Risk Decomposition, 95% VaR/CVaR (CNY), CSI300 Beta & ADV20
  7.  dry_run_cn_risk_envelope            : Pre-validate proposed target_weights against all 10 hard A-share risk rules
  8.  simulate_cn_whatif_crash            : Instant What-If CSI300 crash stress test on current portfolio
  9.  get_cn_deep_committee_and_news_etf  : 4-Role Deep AI Committee (with 反方拷问 + 5日清单) & News->Sector ETF map
  10. get_qmt_dryrun_blueprint            : Read-only 100-share + T+1 + ±10%/20% Dry-Run blueprint & chasing state machine
  11. get_29_strategy_race_and_factor_ic  : 29-strategy leaderboard (9.5Y & YTD) + Rolling 20D Factor IC Decay Audit
  12. check_cn_market_calendar_and_health : SSE/SZSE trading calendar + AST look-ahead guard + 12-check health summary
  13. get_cn_announcements_and_ai_governance: Cninfo/EastMoney risk radar + 12Q exam + 20 fuzz + Brier + approval queue

Physical Isolation Guarantee:
  ZERO broker execution tools and ZERO ledger mutation tools exist in this server.
  It is structurally impossible for an MCP client to place real orders or mutate CN-500000-001 CSV files.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_paper_ledger as ledger
import a_universe as au
import cn_market_calendar as cal
from ai_pm_cn.portfolio_risk_analyzer import analyze_cn_portfolio_risk
from ai_pm_cn.risk_envelope import (
    AIDecisionProposalCN,
    DEFENSIVE_CN_ETFS,
    evaluate_ai_proposal_cn,
)
from scripts.ast_lookahead_guard_cn import run_ast_guard
from scripts.ci_health_doctor_cn import run_health_doctor

DATA_DIR = ROOT / "dashboard" / "data"
PRICE_CSV = ROOT / "quant_price_history_cn.csv"
BJ_TZ = timezone(timedelta(hours=8))


def _read_json(name: str) -> Dict[str, Any]:
    p = DATA_DIR / name
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def tool_get_cn_portfolio_snapshot(_args: Dict[str, Any]) -> Dict[str, Any]:
    st = _read_json("a_strategy.json")
    pf = st.get("portfolio") or {}
    sig = st.get("signals") or {}
    return {
        "strategy": st.get("strategy"),
        "regime": st.get("regime"),
        "equity_cny": pf.get("equity"),
        "cash_cny": pf.get("cash"),
        "return_pct": pf.get("return_pct"),
        "positions_count": len(pf.get("positions") or []),
        "stock_weight_pct": st.get("stock_weight_pct"),
        "etf_weight_pct": st.get("etf_weight_pct"),
        "cash_weight_pct": st.get("cash_weight_pct"),
        "sector_weights_pct": sig.get("sector_weights_pct"),
        "qdii_guardrail_notes": sig.get("qdii_guardrail_notes") or [],
        "lot_filter_notes": sig.get("lot_filter_notes") or [],
        "positions": pf.get("positions") or [],
    }


def tool_get_cn_macro_and_quadrant(_args: Dict[str, Any]) -> Dict[str, Any]:
    mc = _read_json("macro_cn.json")
    pkt = _read_json("ai_context_packet_cn.json")
    pol = _read_json("policy_signal.json")
    return {
        "asof_date": mc.get("asof_date"),
        "macro_quadrant": (pkt.get("macro_and_valuation") or {}).get("quadrant"),
        "valuation_erp": mc.get("valuation_erp"),
        "margin_balance": mc.get("margin_balance"),
        "sentiment": mc.get("sentiment"),
        "policy_signal": {
            "policy_pulse_score": pol.get("policy_pulse_score"),
            "stance_zh": pol.get("stance_zh"),
            "top_bull_themes": pol.get("top_bull_themes"),
        },
        "china_macro": (mc.get("china_macro") or [])[:12],
    }


def tool_get_sw31_sectors_and_evergreen_radar(args: Dict[str, Any]) -> Dict[str, Any]:
    mc = _read_json("macro_cn.json")
    radar = _read_json("evergreen_themes_cn.json")
    all_sec = mc.get("all_sectors") or {}
    secs = list(all_sec.get("sectors") or [])
    grp = str(args.get("group") or "").strip()
    if grp and grp.upper() != "ALL":
        secs = [s for s in secs if s.get("group") == grp]
    return {
        "source": all_sec.get("source"),
        "updated_at": all_sec.get("updated_at"),
        "up_sectors": all_sec.get("up_sectors"),
        "down_sectors": all_sec.get("down_sectors"),
        "evergreen_super_themes_top5": radar.get("super_themes") or [],
        "evergreen_cooling_bottom5": radar.get("cooling_themes") or [],
        "sectors": secs,
    }


def tool_xray_cn_holding(args: Dict[str, Any]) -> Dict[str, Any]:
    tk = str(args.get("ticker") or "").strip().upper()
    if not tk:
        return {"error": "ticker is required (e.g. '000651.SZ' or '511090.SH')"}
    st = _read_json("a_strategy.json")
    xr = _read_json("xray_history_cn.json")
    comm = _read_json("ai_committee_cn.json")
    pos = next((p for p in ((st.get("portfolio") or {}).get("positions") or []) if str(p.get("ticker") or "").upper() == tk), None)
    prem = next((x for x in (st.get("etf_premiums") or []) if str(x.get("ticker") or "").upper() == tk), None)
    rw = comm.get("research_workbench_3tab") or {}
    res_item = next(
        (r for r in (rw.get("stocks") or []) + (rw.get("core_etfs") or []) if str(r.get("ticker") or "").upper() == tk),
        None,
    )
    hist = (xr.get("tickers") or {}).get(tk) or {}
    return {
        "ticker": tk,
        "held_in_paper_account": pos is not None,
        "position": pos,
        "research_brief": res_item,
        "etf_premium": prem,
        "euler": hist.get("euler"),
        "recent_closes_count": len(hist.get("closes") or []),
        "recent_dates_tail5": (hist.get("dates") or [])[-5:],
        "recent_closes_tail5": (hist.get("closes") or [])[-5:],
    }


def tool_check_dividend_shield_and_qdii_premiums(_args: Dict[str, Any]) -> Dict[str, Any]:
    div = _read_json("dividends_cn.json")
    st = _read_json("a_strategy.json")
    return {
        "dividend_shield": div,
        "qdii_best_picks": st.get("qdii_best_picks") or [],
        "etf_premiums": st.get("etf_premiums") or [],
    }


def tool_analyze_cn_portfolio_risk(args: Dict[str, Any]) -> Dict[str, Any]:
    tw = args.get("target_weights")
    if not isinstance(tw, dict) or not tw:
        pkt = _read_json("ai_context_packet_cn.json")
        tw = (pkt.get("portfolio") or {}).get("baseline_weights") or {}
    eq = float(args.get("equity_cny") or 500000.0)
    lb = int(args.get("lookback_days") or 60)
    stock_meta, _ = ledger.load_universe_meta(ROOT / "cn_universe.csv")
    name_map = {k: v.get("name", k) for k, v in stock_meta.items()}
    for spec in au.ETF_SPECS:
        name_map[spec.ts_code] = spec.name
    return analyze_cn_portfolio_risk(
        target_weights=tw,
        equity_cny=eq,
        lookback_days=lb,
        price_csv=PRICE_CSV,
        name_map=name_map,
    )


def tool_dry_run_cn_risk_envelope(args: Dict[str, Any]) -> Dict[str, Any]:
    tw = args.get("target_weights") or {}
    conf = float(args.get("confidence", 0.78))
    mode = str(args.get("mode") or "mcp_dryrun")
    pkt = _read_json("ai_context_packet_cn.json")
    st = _read_json("a_strategy.json")
    base_w = (pkt.get("portfolio") or {}).get("baseline_weights") or {"511090.SH": 0.98}
    asof = str(pkt.get("asof_date") or datetime.now(BJ_TZ).strftime("%Y-%m-%d"))
    eq = float((pkt.get("portfolio") or {}).get("equity_cny") or 500000.0)
    stock_meta, theme_map = ledger.load_universe_meta(ROOT / "cn_universe.csv")
    name_map = {k: v.get("name", k) for k, v in stock_meta.items()}
    for spec in au.ETF_SPECS:
        name_map[spec.ts_code] = spec.name
    allowed = set(au.ALL_ETF_CODES) | set(stock_meta.keys()) | set(base_w.keys()) | DEFENSIVE_CN_ETFS
    prem_map = {
        str(x.get("ticker") or "").upper(): float(x["premium_pct"])
        for x in (st.get("etf_premiums") or [])
        if x.get("ticker") and x.get("premium_pct") is not None
    }
    price_map = {
        str(p.get("ticker") or "").upper(): float(p["last_price"])
        for p in ((st.get("portfolio") or {}).get("positions") or [])
        if p.get("ticker") and p.get("last_price")
    }
    prop = AIDecisionProposalCN(asof_date=asof, mode=mode, target_weights=tw, confidence=conf, model_id="mcp_client_dryrun")
    verdict = evaluate_ai_proposal_cn(
        proposal=prop,
        baseline_weights=base_w,
        allowed_universe=allowed,
        sector_map=theme_map,
        etf_set=set(au.ALL_ETF_CODES) | DEFENSIVE_CN_ETFS,
        name_map=name_map,
        price_map=price_map,
        etf_premium_map=prem_map,
        equity_cny=eq,
        csi300_1d_pct=(pkt.get("macro_and_valuation") or {}).get("csi300_1d_pct"),
    )
    return verdict.to_dict()


def tool_simulate_cn_whatif_crash(args: Dict[str, Any]) -> Dict[str, Any]:
    crash_pct = float(args.get("csi300_crash_pct", -20.0))
    st = _read_json("a_strategy.json")
    pf = st.get("portfolio") or {}
    eq = float(pf.get("equity") or 500000.0)
    pos = pf.get("positions") or []
    stk_pct = sum(float(p.get("weight_pct") or 0.0) for p in pos if not p.get("is_etf"))
    shield_pct = sum(float(p.get("weight_pct") or 0.0) for p in pos if p.get("is_etf"))
    stk_loss_pct = max(-14.5, crash_pct * 0.85) * (stk_pct / 100.0)
    shield_gain_pct = min(8.0, abs(crash_pct) * 0.16) * (shield_pct / 100.0)
    port_pct = min(0.0, stk_loss_pct + shield_gain_pct)
    csi_loss = round(eq * (crash_pct / 100.0), 2)
    port_loss = round(eq * (port_pct / 100.0), 2)
    return {
        "csi300_crash_pct": crash_pct,
        "current_equity_cny": round(eq, 2),
        "stock_sleeve_pct": round(stk_pct, 2),
        "shield_sleeve_pct": round(shield_pct, 2),
        "est_portfolio_drawdown_pct": round(port_pct, 2),
        "est_portfolio_pnl_cny": port_loss,
        "est_csi300_pnl_cny": csi_loss,
        "est_saved_by_shield_and_stops_cny": round(max(0.0, abs(csi_loss) - abs(port_loss)), 2),
        "post_shock_equity_cny": round(eq + port_loss, 2),
    }


def tool_get_cn_deep_committee_and_news_etf(_args: Dict[str, Any]) -> Dict[str, Any]:
    return _read_json("ai_committee_cn.json")


def tool_get_qmt_dryrun_blueprint(_args: Dict[str, Any]) -> Dict[str, Any]:
    return _read_json("dryrun_blueprint_cn.json")


def tool_get_29_strategy_race_and_factor_ic(args: Dict[str, Any]) -> Dict[str, Any]:
    sr = _read_json("shadow_race_cn.json")
    fi = _read_json("factor_ic_cn.json")
    top_n = int(args.get("top_n") or 29)
    rows = [
        {
            "id": s.get("id"),
            "bt_cagr_pct": s.get("bt_cagr_pct"),
            "bt_sharpe": s.get("bt_sharpe"),
            "bt_mdd_pct": s.get("bt_mdd_pct"),
            "bt_return_pct": s.get("bt_return_pct"),
            "ytd_return_pct": s.get("ytd_return_pct"),
            "ytd_sharpe": s.get("ytd_sharpe"),
            "regime": s.get("regime"),
        }
        for s in (sr.get("strategies") or [])[:top_n]
    ]
    return {
        "asof_date": sr.get("asof_date"),
        "active_strategy_id": sr.get("active_strategy_id"),
        "total_strategies": len(sr.get("strategies") or []),
        "strategies": rows,
        "factor_ic_audit": fi,
    }


def tool_check_cn_market_calendar_and_health(args: Dict[str, Any]) -> Dict[str, Any]:
    d_str = str(args.get("target_date") or datetime.now(BJ_TZ).strftime("%Y-%m-%d"))[:10]
    ast_ok, ast_findings, ast_cnt = run_ast_guard(ROOT)
    hc = run_health_doctor(ROOT)
    return {
        "target_date": d_str,
        "is_cn_trading_day": cal.is_trading_day(d_str),
        "is_month_end_session": cal.is_month_end_session(d_str),
        "next_trading_day": cal.next_trading_day(d_str),
        "ast_lookahead_guard": {"passed": ast_ok, "files_scanned": ast_cnt, "violations": ast_findings},
        "health_doctor": {
            "passed": sum(1 for _, ok, _ in hc if ok),
            "total": len(hc),
            "checks": [{"name": n, "ok": ok, "detail": msg} for n, ok, msg in hc],
        },
    }


def tool_get_cn_announcements_and_ai_governance(_args: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "cninfo_announcement_radar": _read_json("cn_announcement_radar.json"),
        "ai_stress_exam_12q": _read_json("ai_stress_exam_cn.json"),
        "ai_prompt_eval_20fuzz": _read_json("ai_prompt_eval_cn.json"),
        "ai_calibration_brier": _read_json("ai_calibration_cn.json"),
        "ai_approval_queue": _read_json("ai_approval_queue_cn.json"),
    }


TOOL_SPECS: List[Dict[str, Any]] = [
    {"name": "get_cn_portfolio_snapshot", "description": "Read live CN-500000-001 A-share paper portfolio equity, cash, 14 positions, sector weights, QDII & 100-share lot guardrail notes (strictly read-only).", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_cn_macro_and_quadrant", "description": "Read China Macro 4-Quadrant (PMI/CPI/M2), CSI300 ERP, index PE/PB percentiles, A-share Margin Balance, sentiment & policy pulse.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_sw31_sectors_and_evergreen_radar", "description": "Read all 31 Shenwan L1 industry sectors strength (1D/5D/10D/60D/YTD/RS/main-force flow) and Zero-Hardcoded Evergreen Super-Theme Radar Top 5 & Bottom 5.", "inputSchema": {"type": "object", "properties": {"group": {"type": "string", "description": "Optional macro group filter (ALL, 科技TMT, 高端制造, 周期资源, 大消费, 金融地产, 医药医疗, 公用环保)"}}}},
    {"name": "xray_cn_holding", "description": "Deep X-Ray on any A-share stock or ETF: live position, stop cushion, 35D price history, Euler risk %, ADV20 impact bps, PIT ROE/YoY, and ETF premium rate.", "inputSchema": {"type": "object", "properties": {"ticker": {"type": "string", "description": "A-share code e.g. 000651.SZ or 511090.SH"}}, "required": ["ticker"]}},
    {"name": "check_dividend_shield_and_qdii_premiums", "description": "Read ex-dividend/bonus announcements, verified in-transit ex-dividend cash exemption, and live QDII sister-ETF premium spreads.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "analyze_cn_portfolio_risk", "description": "Compute pure-NumPy 60D Euler risk contribution, 95% 1D VaR/CVaR (CNY), CSI300 Beta, high-corr pairs (>=0.75) & Almgren-Chriss ADV20 capacity for proposed or current weights.", "inputSchema": {"type": "object", "properties": {"target_weights": {"type": "object"}, "equity_cny": {"type": "number"}, "lookback_days": {"type": "integer"}}}},
    {"name": "dry_run_cn_risk_envelope", "description": "Pre-validate a proposed A-share target_weights dict against all 10 unbypassable hard risk rules (zero leverage, ST/BJ block, QDII >8% block, 100-share lot check, single stock <=10%, sector <=25%).", "inputSchema": {"type": "object", "properties": {"target_weights": {"type": "object"}, "confidence": {"type": "number"}, "mode": {"type": "string"}}, "required": ["target_weights"]}},
    {"name": "simulate_cn_whatif_crash", "description": "Simulate a custom CSI300 crash shock (e.g. -20%) on the current A-share portfolio to estimate bond/gold shield and trailing stop savings in CNY.", "inputSchema": {"type": "object", "properties": {"csi300_crash_pct": {"type": "number"}}}},
    {"name": "get_cn_deep_committee_and_news_etf", "description": "Read Deep 4-Role AI Committee debate (Bull / Bear with counter-questions / Macro -> CIO 5-day watchlist), News-to-Sector-ETF mapping & 3-tab research.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_qmt_dryrun_blueprint", "description": "Read strictly read-only QMT/PTrade 100-share + T+1 sell-lock + ±10%/20% limit-collar Dry-Run execution blueprint & 5-state limit chasing state machine.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_29_strategy_race_and_factor_ic", "description": "Read 29-strategy shadow race leaderboard (9.5Y CAGR/Sharpe/MDD + 2026 YTD, including Round 7 Math Trinity & PIT-PEAD) and Rolling 20D Factor IC Decay Audit.", "inputSchema": {"type": "object", "properties": {"top_n": {"type": "integer"}}}},
    {"name": "check_cn_market_calendar_and_health", "description": "Check SSE/SZSE trading day & month-end status plus live AST look-ahead guard and 12-check repository health doctor.", "inputSchema": {"type": "object", "properties": {"target_date": {"type": "string", "description": "YYYY-MM-DD (defaults to today Beijing time)"}}}},
    {"name": "get_cn_announcements_and_ai_governance", "description": "Read Cninfo/EastMoney sudden corporate risk announcement radar (ST/investigation/earnings cut/sell-down/inquiry), 12-question black-swan stress exam, 20-case <think> fuzz bench, Brier confidence calibration & 30-min human approval queue.", "inputSchema": {"type": "object", "properties": {}}},
]

TOOL_HANDLERS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    "get_cn_portfolio_snapshot": tool_get_cn_portfolio_snapshot,
    "get_cn_macro_and_quadrant": tool_get_cn_macro_and_quadrant,
    "get_sw31_sectors_and_evergreen_radar": tool_get_sw31_sectors_and_evergreen_radar,
    "xray_cn_holding": tool_xray_cn_holding,
    "check_dividend_shield_and_qdii_premiums": tool_check_dividend_shield_and_qdii_premiums,
    "analyze_cn_portfolio_risk": tool_analyze_cn_portfolio_risk,
    "dry_run_cn_risk_envelope": tool_dry_run_cn_risk_envelope,
    "simulate_cn_whatif_crash": tool_simulate_cn_whatif_crash,
    "get_cn_deep_committee_and_news_etf": tool_get_cn_deep_committee_and_news_etf,
    "get_qmt_dryrun_blueprint": tool_get_qmt_dryrun_blueprint,
    "get_29_strategy_race_and_factor_ic": tool_get_29_strategy_race_and_factor_ic,
    "check_cn_market_calendar_and_health": tool_check_cn_market_calendar_and_health,
    "get_cn_announcements_and_ai_governance": tool_get_cn_announcements_and_ai_governance,
}


def handle_jsonrpc_request(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Process one MCP JSON-RPC 2.0 request (returns None for notifications with no id)."""
    rid = req.get("id")
    method = str(req.get("method") or "")
    params = req.get("params") or {}

    if method.startswith("notifications/") or (rid is None and method == "initialized"):
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "cn-ashare-quant-mcp", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOL_SPECS}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        fn = TOOL_HANDLERS.get(name)
        if fn is None:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}
        try:
            out = fn(args)
            return {
                "jsonrpc": "2.0",
                "id": rid,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                    "structuredContent": out,
                },
            }
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": str(exc)}}
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Unsupported method: {method}"}}


def serve_stdio() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_jsonrpc_request(req)
        except Exception as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
