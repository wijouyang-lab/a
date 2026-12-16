# -*- coding: utf-8 -*-
"""Unified DeepSeek AI Client for wijouyang-lab/a (Zero Claude/GPT Fallback).

Supports two zero-dependency auth modes (OpenAI-compatible /v1/chat/completions):
  1. Official DeepSeek API:
       DEEPSEEK_API_KEY (+ optional DEEPSEEK_BASE_URL, default https://api.deepseek.com)
       default model: deepseek-chat (or DEEPSEEK_MODEL env)
  2. Existing ClawSocket Relay (same as wijouyang-lab/us):
       CLAWSOCKET_API_KEY + CLAWSOCKET_BASE_URL
       default model: deepseek-flash (or CLAWSOCKET_LIVE_MODEL / DEEPSEEK_MODEL env)

Never falls back to Claude or GPT. Fails closed cleanly (returns None) when unset or on network error.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Dict, List, Optional, Tuple

DEFAULT_DEEPSEEK_URL = "https://api.deepseek.com"
DEFAULT_OFFICIAL_MODEL = "deepseek-chat"
DEFAULT_RELAY_MODEL = "deepseek-flash"


def normalize_chat_endpoint(base_url: str) -> str:
    root = str(base_url or DEFAULT_DEEPSEEK_URL).strip().rstrip("/")
    for suffix in ("/v1/chat/completions", "/v1/responses", "/v1/messages", "/v1"):
        if root.lower().endswith(suffix):
            root = root[: -len(suffix)]
            break
    return f"{root}/v1/chat/completions"


def resolve_deepseek_config(env: Optional[Dict[str, str]] = None) -> Optional[Tuple[str, str, str]]:
    """Return (endpoint_url, api_key, model) or None if no DeepSeek credentials are set."""
    cfg = env if env is not None else os.environ
    ds_key = (cfg.get("DEEPSEEK_API_KEY") or "").strip()
    if ds_key:
        base = (cfg.get("DEEPSEEK_BASE_URL") or DEFAULT_DEEPSEEK_URL).strip()
        model = (cfg.get("DEEPSEEK_MODEL") or DEFAULT_OFFICIAL_MODEL).strip()
        if "deepseek" not in model.lower():
            model = DEFAULT_OFFICIAL_MODEL
        return normalize_chat_endpoint(base), ds_key, model

    cs_key = (cfg.get("CLAWSOCKET_API_KEY") or "").strip()
    cs_base = (cfg.get("CLAWSOCKET_BASE_URL") or "").strip()
    if cs_key and cs_base:
        model = (
            cfg.get("DEEPSEEK_MODEL")
            or cfg.get("CLAWSOCKET_LIVE_MODEL")
            or DEFAULT_RELAY_MODEL
        ).strip()
        if "deepseek" not in model.lower():
            model = DEFAULT_RELAY_MODEL
        return normalize_chat_endpoint(cs_base), cs_key, model

    return None


def chat_json(
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
    max_tokens: int = 500,
    timeout: int = 25,
    env: Optional[Dict[str, str]] = None,
) -> Optional[dict]:
    """Call DeepSeek and parse a JSON object response. Returns None on skip/failure."""
    resolved = resolve_deepseek_config(env)
    if not resolved:
        return None
    endpoint, api_key, model = resolved

    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "cn-deepseek-terminal/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
        content = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        if isinstance(parsed, dict):
            parsed["_model"] = body.get("model") or model
            return parsed
    except Exception as e:
        print(f"[INFO] DeepSeek call skipped cleanly ({type(e).__name__}: {e})")
    return None
