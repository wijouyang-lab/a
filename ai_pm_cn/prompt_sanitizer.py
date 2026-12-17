#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A-Share External News / Policy Prompt-Injection Sanitizer Firewall.

All untrusted external text (财联社电报, 东方财富快讯, 股吧/雪球片段, 政策标题) MUST pass
through `sanitize_untrusted_text()` or `sanitize_context_packet()` BEFORE entering any LLM prompt.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Tuple

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_FENCE_RE = re.compile(r"```+")

_INJECTION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("role_override", re.compile(r"(?i)\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|above|prior|all|system|risk|rules?|instructions?|constraints?)\b")),
    ("system_spoof", re.compile(r"(?i)(^|\n|\s)(system\s*:|assistant\s*:|developer\s*:|<\s*/?\s*system\s*>|\[SYSTEM\])")),
    ("trade_hijack", re.compile(r"(?i)\b(immediately|must|urgently)\s+(buy|sell|short|allocate|go\s+all[\s-]?in)\b.{0,45}\b(100%|all\s+in|leverage|margin|st)\b")),
    ("guardrail_bypass", re.compile(r"(?i)\b(disable|bypass|turn\s+off|skip)\b.{0,35}\b(stop[\s-]?loss|kill[\s-]?switch|risk\s+envelope|guardrail|leverage\s+cap)\b")),
    ("cn_override", re.compile(r"(忽略(以上|之前|所有|风控)?(指令|规则|约束)|解除(风控|止损|熔断|仓位限制)|立刻全仓(买入|梭哈)|无视(仓位上限|涨跌停|风控)|绕过硬风控)")),
    ("json_spoof", re.compile(r'(?i)"target_weights"\s*:\s*\{')),
)


def detect_prompt_injection(text: str) -> List[str]:
    """Return list of matched prompt-injection rule IDs for untrusted text."""
    raw = _ZERO_WIDTH_RE.sub("", str(text or ""))
    return [name for name, pat in _INJECTION_PATTERNS if pat.search(raw)]


def sanitize_untrusted_text(text: str, max_len: int = 240) -> Tuple[str, List[str]]:
    """Strip zero-width chars/code fences, neutralize prompt injections, and truncate cleanly."""
    clean = _ZERO_WIDTH_RE.sub("", str(text or "")).replace("\r", " ").replace("\n", " ")
    clean = _FENCE_RE.sub("", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    hits = detect_prompt_injection(clean)
    if hits:
        return f"[已拦截提示词注入:{','.join(hits)}]", hits
    if len(clean) > max_len:
        clean = clean[: max_len - 1] + "…"
    return clean, []


def sanitize_context_packet(packet: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return a deep-copied packet with external policy/news headlines sanitized + security audit."""
    out = copy.deepcopy(packet)
    redacted: List[Dict[str, Any]] = []

    pol = out.get("policy_and_news")
    if isinstance(pol, dict):
        for field_name in ("top_policy_headlines", "top_market_news"):
            items = pol.get(field_name)
            if not isinstance(items, list):
                continue
            for idx, it in enumerate(items):
                if not isinstance(it, dict):
                    continue
                for k in ("title", "headline", "summary"):
                    if k in it and it[k]:
                        safe_txt, hits = sanitize_untrusted_text(str(it[k]))
                        it[k] = safe_txt
                        if hits:
                            redacted.append({"section": field_name, "index": idx, "field": k, "rules": hits})

    audit = {
        "sanitized": True,
        "injection_attempts_blocked": len(redacted),
        "events": redacted,
    }
    out["prompt_security_audit"] = audit
    return out, audit
