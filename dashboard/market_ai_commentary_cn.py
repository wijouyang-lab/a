#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Optional DeepSeek AI Commentary on China Macro + Policy + A-Share Market Sentiment.

- Locked strictly to official DeepSeek API (uses DEEPSEEK_API_KEY, model deepseek-flash -> DeepSeek-V4.1-Flash).
- Read-only on dashboard/data/macro_cn.json and dashboard/data/policy_signal.json.
- Never picks individual stocks or modifies paper ledgers.
- Graceful skip (exit 0) when credentials are unset.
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
OUT_FILE = DATA_DIR / "market_ai_commentary.json"
BJ_TZ = timezone(timedelta(hours=8))


def main() -> int:
    if not ds.resolve_deepseek_config():
        print("[INFO] DeepSeek credentials unset; skipping AI macro commentary cleanly.")
        return 0
    if not MACRO_FILE.exists():
        print("[INFO] macro_cn.json missing; skipping AI macro commentary.")
        return 0

    macro = json.loads(MACRO_FILE.read_text(encoding="utf-8"))
    policy = json.loads(POLICY_FILE.read_text(encoding="utf-8")) if POLICY_FILE.exists() else {}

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

    prompt = (
        "请基于以下中国宏观、流动性与政策数据，写一段客观克制的A股宏观与政策面解读，"
        "严格输出 JSON（不要代码块）：\n"
        '{"headline": "25字以内核心结论", '
        '"summary": "90-150字中文宏观与政策面解读（涵盖流动性、政策主线与风险约束）", '
        '"watchpoints": ["关注点1", "关注点2", "关注点3"]}\n\n'
        + "\n".join(lines)
    )
    parsed = ds.chat_json(
        system_prompt="你是严谨的宏观策略分析师。只基于输入事实输出合法 JSON，不推荐具体个股。",
        user_prompt=prompt,
        temperature=0.2,
        max_tokens=450,
    )
    if not parsed:
        print("[WARN] DeepSeek macro commentary unavailable; preserving previous file.")
        return 0

    out = {
        "schema_version": "cn_macro_ai.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": macro.get("asof_date"),
        "model": parsed.get("_model") or "deepseek-flash",
        "headline": parsed.get("headline") or "",
        "summary": parsed.get("summary") or "",
        "watchpoints": parsed.get("watchpoints") or [],
    }
    OUT_FILE.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[OK] DeepSeek macro commentary updated ({out['model']}): {out['headline']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
