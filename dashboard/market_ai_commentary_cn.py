#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DeepSeek V4.1 Commentary on China Macro + Policy + Live A20_STK_ALLWEATHER_55 Portfolio Posture.

- Locked strictly to official DeepSeek API (uses DEEPSEEK_API_KEY, model deepseek-flash -> fallback deepseek-chat).
- Read-only on dashboard/data/macro_cn.json, policy_signal.json, and a_strategy.json.
- Never picks individual stocks or modifies paper ledgers.
- When DEEPSEEK_API_KEY is unset and no prior commentary exists, writes a deterministic, zero-hallucination
  quantitative rule brief (clearly tagged `quant-rule-brief`) so Tab 3 is never blank.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import deepseek_client as ds

DATA_DIR = REPO_ROOT / "dashboard" / "data"
MACRO_FILE = DATA_DIR / "macro_cn.json"
POLICY_FILE = DATA_DIR / "policy_signal.json"
STRAT_FILE = DATA_DIR / "a_strategy.json"
OUT_FILE = DATA_DIR / "market_ai_commentary.json"
BJ_TZ = timezone(timedelta(hours=8))


def _build_rule_brief(macro: dict, policy: dict, strat: dict) -> dict:
    sent = macro.get("sentiment") or {}
    sid = ((strat.get("strategy") or {}).get("id")) or "A20_STK_ALLWEATHER_55"
    reg = strat.get("regime") or "A20_STOCK_FORTRESS_TILT"
    pf = strat.get("portfolio") or {}
    pos = pf.get("positions") or []
    stance = sent.get("policy_stance_zh") or policy.get("stance_zh") or "政策中性"
    pp = sent.get("policy_pulse_score") or policy.get("policy_pulse_score") or 50.0
    b50 = sent.get("breadth50_pct")
    tr = sent.get("turnover_ratio")
    bull_th = [x.get("theme") for x in (policy.get("top_bull_themes") or [])[:3] if x.get("theme")]
    top_p = "、".join(f"{x.get('name')}({x.get('weight_pct')}%)" for x in pos[:4]) if pos else "等待建仓"
    headline = f"{stance}（脉冲{pp:.0f}）· {sid} 防守盾护航"
    summary = (
        f"当前全A综合情绪 {sent.get('composite_score', 50)}/100（{sent.get('rating_zh', '中性')}），"
        f"MA50广度 {b50 if b50 is not None else '—'}%、成交热度 {tr if tr is not None else '—'}x，"
        f"政策面呈「{stance}」，催化主线集中于{'、'.join(bull_th) if bull_th else '红利与稳增长'}。"
    )
    portfolio_note = (
        f"主策略 {sid} 当前处于 {reg} 状态，实持 {len(pos)} 只标的"
        f"（前重仓：{top_p}），以久期中国国债与低相关性全球资产对冲大盘年线下方波动。"
    )
    watchpoints = [
        f"沪深300年线位置与广度能否重回 50%+ 确认趋势反转",
        f"中债 10Y 收益率 63 日变动（决定 30Y/10Y 国债盾久期配置）",
        f"政策催化主线：{' / '.join(bull_th) if bull_th else '财政发力与高股息中特估'}",
    ]
    return {
        "schema_version": "cn_macro_ai.v2",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": macro.get("asof_date"),
        "model": "quant-rule-brief (等待 DEEPSEEK_API_KEY 云端触发)",
        "headline": headline,
        "summary": summary,
        "portfolio_note": portfolio_note,
        "watchpoints": watchpoints,
    }


def main() -> int:
    if not MACRO_FILE.exists():
        print("[INFO] macro_cn.json missing; skipping commentary.")
        return 0

    macro = json.loads(MACRO_FILE.read_text(encoding="utf-8"))
    policy = json.loads(POLICY_FILE.read_text(encoding="utf-8")) if POLICY_FILE.exists() else {}
    strat = json.loads(STRAT_FILE.read_text(encoding="utf-8")) if STRAT_FILE.exists() else {}

    if not ds.resolve_deepseek_config():
        cur_sid = ((strat.get("strategy") or {}).get("id")) or "A20_STK_ALLWEATHER_55"
        need_refresh = not OUT_FILE.exists()
        if not need_refresh:
            try:
                old = json.loads(OUT_FILE.read_text(encoding="utf-8"))
                old_mod = str(old.get("model") or "")
                old_note = str(old.get("portfolio_note") or "") + str(old.get("headline") or "")
                if "quant-rule-brief" in old_mod or (cur_sid not in old_note):
                    need_refresh = True
            except Exception:
                need_refresh = True
        if need_refresh:
            brief = _build_rule_brief(macro, policy, strat)
            OUT_FILE.write_text(json.dumps(brief, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"[OK] Wrote refreshed quant rule brief ({cur_sid}) -> {OUT_FILE.name}")
        else:
            print("[INFO] DeepSeek credentials unset; preserving existing DeepSeek commentary.")
        return 0

    lines = []
    sent = macro.get("sentiment") or {}
    lines.append(
        f"【A股情绪综合】得分 {sent.get('composite_score')}/100 ({sent.get('rating_zh')})，"
        f"Breadth50={sent.get('breadth50_pct')}%，成交额热度={sent.get('turnover_ratio')}x，"
        f"政策脉冲={sent.get('policy_pulse_score')}/100 ({sent.get('policy_stance_zh')})"
    )
    for m in (macro.get("china_macro") or [])[:10]:
        lines.append(f"- {m['name']}: {m.get('value')}{m.get('unit','')} (前值 {m.get('prev')}, {m.get('period')})")
    bull_th = [f"{x['theme']}({x['score']:+.2f})" for x in (policy.get("top_bull_themes") or [])]
    if bull_th:
        lines.append("【政策催化靠前主线】" + "、".join(bull_th))

    sid = ((strat.get("strategy") or {}).get("id")) or "A20_STK_ALLWEATHER_55"
    pf = strat.get("portfolio") or {}
    pos = pf.get("positions") or []
    if pos:
        top_str = "、".join(f"{x.get('name')}({x.get('weight_pct')}%)" for x in pos[:6])
        lines.append(
            f"【当前模拟盘主策略】{sid}，状态 {strat.get('regime')}，总净值 ¥{pf.get('equity', 500000):,.0f} "
            f"(累计 {pf.get('return_pct', 0):+.2f}%)，共 {len(pos)} 只持仓：{top_str}"
        )

    prompt = (
        "请基于以下中国宏观、流动性、政策数据以及当前模拟组合持仓结构，写一段客观克制的中文投研解盘，"
        "严格输出 JSON（不要代码块）：\n"
        '{"headline": "25字以内核心结论", '
        '"summary": "90-140字宏观流动性与政策面解读", '
        '"portfolio_note": "60-100字对当前模拟盘仓位结构与风险对冲姿态的客观诊断（严禁荐股）", '
        '"watchpoints": ["关注点1", "关注点2", "关注点3"]}\n\n'
        + "\n".join(lines)
    )
    parsed = ds.chat_json(
        system_prompt="你是严谨的量化宏观分析师。只基于输入事实输出合法 JSON，不推荐具体个股。",
        user_prompt=prompt,
        temperature=0.2,
        max_tokens=550,
    )
    if not parsed:
        if not OUT_FILE.exists():
            brief = _build_rule_brief(macro, policy, strat)
            OUT_FILE.write_text(json.dumps(brief, indent=2, ensure_ascii=False), encoding="utf-8")
        print("[WARN] DeepSeek macro commentary unavailable; preserved fallback/previous file.")
        return 0

    out = {
        "schema_version": "cn_macro_ai.v2",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": macro.get("asof_date"),
        "model": parsed.get("_model") or "deepseek-flash",
        "headline": parsed.get("headline") or "",
        "summary": parsed.get("summary") or "",
        "portfolio_note": parsed.get("portfolio_note") or "",
        "watchpoints": parsed.get("watchpoints") or [],
    }
    OUT_FILE.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[OK] DeepSeek macro & portfolio commentary updated ({out['model']}): {out['headline']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
