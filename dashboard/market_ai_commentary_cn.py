#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Optional AI Commentary on China Macro + Policy + A-Share Market Sentiment.

- Reuses existing CLAWSOCKET_API_KEY + CLAWSOCKET_BASE_URL (locked to deepseek-flash).
- Read-only on dashboard/data/macro_cn.json and dashboard/data/policy_signal.json.
- Never picks individual stocks or modifies paper ledgers.
- Graceful skip (exit 0) when CLAWSOCKET secrets are unset.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "dashboard" / "data"
MACRO_FILE = DATA_DIR / "macro_cn.json"
POLICY_FILE = DATA_DIR / "policy_signal.json"
OUT_FILE = DATA_DIR / "market_ai_commentary.json"
BJ_TZ = timezone(timedelta(hours=8))


def main() -> int:
    api_key = (os.environ.get("CLAWSOCKET_API_KEY") or "").strip()
    base_url = (os.environ.get("CLAWSOCKET_BASE_URL") or "").strip().rstrip("/")
    if not api_key or not base_url:
        print("[INFO] CLAWSOCKET secrets unset; skipping AI macro commentary cleanly.")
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

    model = os.environ.get("CLAWSOCKET_LIVE_MODEL") or os.environ.get("GPT_MODEL") or "deepseek-flash"
    prompt = (
        "请基于以下中国宏观、流动性与政策数据，写一段客观克制的A股宏观与政策面解读，"
        "严格输出 JSON（不要代码块）：\n"
        '{"headline": "25字以内核心结论", '
        '"summary": "90-150字中文宏观与政策面解读（涵盖流动性、政策主线与风险约束）", '
        '"watchpoints": ["关注点1", "关注点2", "关注点3"]}\n\n'
        + "\n".join(lines)
    )
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "你是严谨的宏观策略分析师。只基于输入事实输出合法 JSON，不推荐具体个股。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_tokens": 450,
    }).encode("utf-8")

    endpoint = f"{base_url}/chat/completions" if base_url.endswith("/v1") else f"{base_url}/v1/chat/completions"
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "cn-macro-ai/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
        content = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            print("[WARN] AI output not JSON; preserving previous commentary.")
            return 0
        parsed = json.loads(m.group(0))
        out = {
            "schema_version": "cn_macro_ai.v1",
            "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
            "asof_date": macro.get("asof_date"),
            "model": body.get("model") or model,
            "headline": parsed.get("headline") or "",
            "summary": parsed.get("summary") or "",
            "watchpoints": parsed.get("watchpoints") or [],
        }
        OUT_FILE.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[OK] AI macro commentary updated ({out['model']}): {out['headline']}")
    except Exception as e:
        print(f"[WARN] AI macro commentary failed cleanly ({type(e).__name__}: {e})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
