#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build Sanitized A-Share AI Context Packet (~450-token IC Prompt) + Holding 30D X-Ray History.

Reads live `a_strategy.json`, `macro_cn.json`, `policy_news.json`, `policy_signal.json`,
`quant_price_history_cn.csv`, and `ai_halt_state_cn.json` -> writes:
  - `dashboard/data/ai_context_packet_cn.json` (consumed by `ai_desk.html` & `import_external_verdict.py`)
  - `dashboard/data/xray_history_cn.json`      (30-day real close history + Euler risk per holding for `stock_xray_cn.js`)
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_universe as au
from ai_pm_cn.portfolio_risk_analyzer import analyze_cn_portfolio_risk
from ai_pm_cn.prompt_sanitizer import sanitize_context_packet
from ai_pm_cn.risk_envelope import HALT_STATE_FILE, is_ai_halted

DATA_DIR = ROOT / "dashboard" / "data"
PRICE_CSV = ROOT / "quant_price_history_cn.csv"
OUT_PACKET = DATA_DIR / "ai_context_packet_cn.json"
OUT_XRAY = DATA_DIR / "xray_history_cn.json"
BJ_TZ = timezone(timedelta(hours=8))


def _load_json(p: Path) -> dict:
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _china_macro_quadrant(macro: dict) -> dict:
    """Classify China macro into Bridgewater-style 4 quadrants using PMI / M1-M2 & CPI / PPI."""
    cm = {str(x.get("id") or x.get("name")): x for x in (macro.get("china_macro") or [])}
    pmi = None
    cpi = None
    ppi = None
    m2 = None
    m1 = None
    for x in macro.get("china_macro") or []:
        nm = str(x.get("name") or "")
        v = x.get("value")
        if v is None:
            continue
        try:
            fv = float(v)
        except Exception:
            continue
        if "PMI" in nm and "制造" in nm:
            pmi = fv
        elif "CPI" in nm:
            cpi = fv
        elif "PPI" in nm:
            ppi = fv
        elif "M2" in nm:
            m2 = fv
        elif "M1" in nm:
            m1 = fv

    growth_up = (pmi is not None and pmi >= 50.0)
    infl_up = (cpi is not None and cpi >= 1.5) or (ppi is not None and ppi > 0.0)
    if growth_up and not infl_up:
        quad, desc = "Q1 复苏扩张 (高增长+低通胀)", "利好成长与核心蓝筹权益"
    elif growth_up and infl_up:
        quad, desc = "Q2 过热再通胀 (高增长+高通胀)", "利好上游资源、黄金与大宗商品"
    elif (not growth_up) and infl_up:
        quad, desc = "Q3 类滞胀防御 (弱增长+高通胀)", "利好黄金、能源红利与现金短债"
    else:
        quad, desc = "Q4 通缩宽松 (弱增长+低通胀)", "利好长久期国债、高股息红利与黄金"

    return {
        "quadrant": quad,
        "allocation_hint": desc,
        "pmi": pmi,
        "cpi_yoy": cpi,
        "ppi_yoy": ppi,
        "m2_yoy": m2,
        "m1_yoy": m1,
        "m1_m2_scissors": round(m1 - m2, 2) if (m1 is not None and m2 is not None) else None,
    }


def build_cn_ai_context_packet(
    data_dir: Path = DATA_DIR,
    price_csv: Path = PRICE_CSV,
    out_path: Optional[Path] = OUT_PACKET,
    xray_out_path: Optional[Path] = OUT_XRAY,
) -> Dict[str, Any]:
    strat = _load_json(data_dir / "a_strategy.json")
    macro = _load_json(data_dir / "macro_cn.json")
    pol_sig = _load_json(data_dir / "policy_signal.json")
    pol_news = _load_json(data_dir / "policy_news.json")

    port = strat.get("portfolio") or {}
    positions = port.get("positions") or []
    equity = float(port.get("equity") or 500000.0)
    sid = str((strat.get("strategy") or {}).get("id") or "A20_STK_ALLWEATHER_55")
    asof = str((strat.get("signals") or {}).get("asof_date") or macro.get("asof_date") or datetime.now(BJ_TZ).strftime("%Y-%m-%d"))

    base_w: Dict[str, float] = {}
    name_map: Dict[str, str] = {}
    price_map: Dict[str, float] = {}
    for p in positions:
        tk = str(p.get("ticker") or "").upper()
        if not tk:
            continue
        wp = float(p.get("weight_pct") or 0.0) / 100.0
        if wp > 0:
            base_w[tk] = round(wp, 4)
        name_map[tk] = str(p.get("name") or tk)
        if p.get("last_price"):
            price_map[tk] = float(p["last_price"])
    for spec in au.ETF_SPECS:
        name_map.setdefault(spec.ts_code, spec.name)

    # Euler Risk & ADV20 Liquidity Analysis on live baseline portfolio
    risk_analysis = analyze_cn_portfolio_risk(
        target_weights=base_w,
        equity_cny=equity,
        lookback_days=60,
        price_csv=price_csv,
        name_map=name_map,
    )

    # 30-day real closing prices for X-Ray holding modal
    xray_payload: Dict[str, Any] = {"updated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(), "tickers": {}}
    if price_csv.exists() and positions:
        try:
            hold_tks = sorted({str(p.get("ticker") or "").upper() for p in positions if p.get("ticker")})
            df = pd.read_csv(price_csv, dtype={"date": str, "ticker": str})
            df["ticker"] = df["ticker"].str.upper().str.strip()
            df = df[df["ticker"].isin(hold_tks)].copy()
            df["close"] = pd.to_numeric(df["close"], errors="coerce")
            df = df.dropna(subset=["date", "close"]).sort_values(["ticker", "date"])
            euler_by_tk = {r["ticker"]: r for r in (risk_analysis.get("euler_breakdown") or [])}
            for tk, grp in df.groupby("ticker"):
                tail = grp.tail(35)
                xray_payload["tickers"][tk] = {
                    "dates": [str(d) for d in tail["date"].tolist()],
                    "closes": [round(float(v), 3) for v in tail["close"].tolist()],
                    "euler": euler_by_tk.get(tk),
                }
        except Exception:
            pass
    if xray_out_path is not None:
        xray_out_path.write_text(json.dumps(xray_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # Extract concise macro, valuation, 31-sector leaders/laggards & policy headlines
    val_erp = macro.get("valuation_erp") or {}
    erp_obj = val_erp.get("erp") or {}
    margin_obj = macro.get("margin_balance") or {}
    all_sec = macro.get("all_sectors") or {}
    quad = _china_macro_quadrant(macro)
    halted, halt_reason = is_ai_halted(HALT_STATE_FILE)

    etf_prems = strat.get("etf_premiums") or []
    bubble_qdiis = [
        {"ticker": x["ticker"], "name": x["name"], "premium_pct": x["premium_pct"]}
        for x in etf_prems if float(x.get("premium_pct") or 0.0) >= 8.0
    ]

    csi300_1d = None
    for p in macro.get("pulse") or []:
        if str(p.get("ticker") or "").upper() == "510300.SH":
            csi300_1d = p.get("change_pct")
            break

    top_pol = [
        {
            "title": x.get("headline") or x.get("title") or "",
            "level": x.get("policy_level") or x.get("level") or "B",
            "source": x.get("source"),
            "sentiment": x.get("sentiment"),
        }
        for x in (pol_news.get("policy_items") or [])[:6]
        if (x.get("headline") or x.get("title"))
    ]
    top_news = [
        {
            "title": x.get("headline") or x.get("title") or "",
            "source": x.get("source"),
            "sentiment": x.get("sentiment"),
        }
        for x in (pol_news.get("market_news") or [])[:5]
        if (x.get("headline") or x.get("title"))
    ]

    raw_packet: Dict[str, Any] = {
        "schema_version": "cn_ai_context_packet.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": asof,
        "emergency_halt": {"halted": halted, "reason": halt_reason},
        "portfolio": {
            "portfolio_id": port.get("portfolio_id") or "CN-500000-001",
            "active_strategy_id": sid,
            "regime": strat.get("regime"),
            "equity_cny": round(equity, 2),
            "cash_cny": round(float(port.get("cash") or 0.0), 2),
            "return_pct": port.get("return_pct"),
            "baseline_weights": base_w,
            "positions": [
                {
                    "ticker": p.get("ticker"),
                    "name": p.get("name"),
                    "is_etf": p.get("is_etf"),
                    "weight_pct": p.get("weight_pct"),
                    "pnl_pct": p.get("unrealized_pnl_pct"),
                    "industry": p.get("industry"),
                }
                for p in positions
            ],
        },
        "risk_analytics": risk_analysis,
        "macro_and_valuation": {
            "quadrant": quad,
            "csi300_1d_pct": csi300_1d,
            "csi300_erp_pct": erp_obj.get("erp_pct"),
            "csi300_pe": erp_obj.get("csi300_pe") or erp_obj.get("pe"),
            "cn10y_pct": erp_obj.get("cn10y_pct"),
            "margin_trillion_cny": margin_obj.get("rzrq_trillion"),
            "sentiment_score": (macro.get("sentiment") or {}).get("composite_score"),
            "sentiment_rating": (macro.get("sentiment") or {}).get("rating_zh"),
            "breadth50_pct": (macro.get("sentiment") or {}).get("breadth50_pct"),
        },
        "sector_rotation_31": {
            "up_sectors": all_sec.get("up_sectors"),
            "down_sectors": all_sec.get("down_sectors"),
            "top_1d": all_sec.get("top_1d") or [],
            "bottom_1d": all_sec.get("bottom_1d") or [],
            "top_flow": all_sec.get("top_flow") or [],
        },
        "qdii_bubble_alerts": bubble_qdiis,
        "policy_and_news": {
            "policy_pulse_score": pol_sig.get("policy_pulse_score"),
            "stance_zh": pol_sig.get("stance_zh"),
            "top_bull_themes": (pol_sig.get("top_bull_themes") or [])[:4],
            "top_policy_headlines": top_pol,
            "top_market_news": top_news,
        },
    }

    sanitized, _ = sanitize_context_packet(raw_packet)

    # Assemble compact ~450-token Zero-API-Fee Chinese Investment Committee Prompt
    pos_lines = ", ".join(f"{p['ticker']}({p['name']} {p['weight_pct']}%)" for p in sanitized["portfolio"]["positions"][:14])
    top_sec_str = " / ".join(f"{x['name']}({x['chg_1d']:+.2f}%)" for x in sanitized["sector_rotation_31"]["top_1d"])
    bot_sec_str = " / ".join(f"{x['name']}({x['chg_1d']:+.2f}%)" for x in sanitized["sector_rotation_31"]["bottom_1d"])
    pol_lines = "\n".join(f"- [{x.get('level','B')}] {x.get('title','')}" for x in sanitized["policy_and_news"]["top_policy_headlines"][:4])
    bub_str = ", ".join(f"{x['ticker']}({x['name']}+{x['premium_pct']}%)" for x in bubble_qdiis[:4]) or "无"

    ic_prompt = f"""你是独立 A 股量化多策略投委会 CIO（仅做影子账户决策评估，不触碰实盘）。请基于以下【截至 {asof} 已清洗脱敏数据】，按多头/空头/宏观三视角审视后，输出严格 JSON 决议。

【当前冻结主策略与持仓】
- 策略: {sid} | 状态: {strat.get('regime')} | 净值: ¥{equity:,.0f} (1.0x 零杠杆)
- 当前持仓: {pos_lines or '空仓'}
- 60D年化波动: {risk_analysis.get('ann_vol_pct')}% | 95% 1日VaR: {risk_analysis.get('var_95_1d_pct')}% (¥{risk_analysis.get('var_95_1d_cny')}) | 相对沪深300 Beta: {risk_analysis.get('beta_csi300')}

【宏观四象限 · 估值 · 情绪】
- 宏观象限: {quad['quadrant']} ({quad['allocation_hint']}) | PMI={quad['pmi']} | CPI={quad['cpi_yoy']}% | M2={quad['m2_yoy']}%
- 沪深300 ERP: {erp_obj.get('erp_pct')}% (PE={erp_obj.get('csi300_pe') or erp_obj.get('pe')}, 中债10Y={erp_obj.get('cn10y_pct')}%) | 两融余额: ¥{margin_obj.get('rzrq_trillion')}万亿
- 全A情绪: {(macro.get('sentiment') or {}).get('composite_score')}/100 ({(macro.get('sentiment') or {}).get('rating_zh')}) | 政策脉冲: {pol_sig.get('policy_pulse_score')}/100 ({pol_sig.get('stance_zh')})

【申万31行业强弱 & QDII溢价警报】
- 今日领涨: {top_sec_str or '—'} | 今日领跌: {bot_sec_str or '—'}
- 高溢价禁买QDII(≥+8%): {bub_str}

【近期核心政策标题】
{pol_lines or '- 暂无重大新增政策'}

【10条不可绕过A股硬风控红线】
1. 严格 1.0x 零杠杆，总仓位 <= 0.98，禁止做空；
2. 单只个股 <= 0.10，单只ETF <= 0.35，单一行业 <= 0.25；
3. 禁止 ST/*ST、北交所代码、溢价 >= +8% 的新开仓 QDII、以及 1 手(100股)超出预算的超高价股(如茅台)；
4. 若信心 < 0.60，必须维持主策略原权重。

请严格只输出一个 JSON 对象（不要额外废话），格式：
{{"mode":"baseline_hold|tactical_tilt|defensive_shield","target_weights":{{"511090.SH":0.22,"000651.SZ":0.08}},"confidence":0.78,"vetoed_tickers":[],"thesis":"50字内核心逻辑","invalidation":"明确证伪条件"}}"""

    sanitized["zero_cost_ic_prompt"] = ic_prompt

    if out_path is not None:
        out_path.write_text(json.dumps(sanitized, indent=2, ensure_ascii=False), encoding="utf-8")
    return sanitized


if __name__ == "__main__":
    pkt = build_cn_ai_context_packet()
    print(
        f"[AI Packet CN] asof={pkt['asof_date']}, positions={len(pkt['portfolio']['positions'])}, "
        f"ann_vol={pkt['risk_analytics'].get('ann_vol_pct')}%, beta={pkt['risk_analytics'].get('beta_csi300')}, "
        f"quad={pkt['macro_and_valuation']['quadrant']['quadrant']}"
    )
