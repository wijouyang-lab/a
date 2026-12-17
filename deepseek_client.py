# -*- coding: utf-8 -*-
"""Official DeepSeek AI Client for wijouyang-lab/a.

Uses the official DeepSeek OpenAI-compatible API directly (zero third-party relay):
  - Secret : DEEPSEEK_API_KEY (required for AI commentary; graceful skip when unset)
  - URL    : https://api.deepseek.com/v1/chat/completions (optional DEEPSEEK_BASE_URL override)
  - Model  : deepseek-flash (official DeepSeek API ID for DeepSeek-V4.1-Flash-1214; optional DEEPSEEK_MODEL override e.g. deepseek-v4-pro)

Fails closed cleanly (returns None) when DEEPSEEK_API_KEY is unset or on transient network error.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Dict, Optional, Tuple

DEFAULT_DEEPSEEK_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"


def normalize_chat_endpoint(base_url: str) -> str:
    root = str(base_url or DEFAULT_DEEPSEEK_URL).strip().rstrip("/")
    for suffix in ("/v1/chat/completions", "/chat/completions", "/v1"):
        if root.lower().endswith(suffix):
            root = root[: -len(suffix)]
            break
    return f"{root}/v1/chat/completions"


def resolve_deepseek_config(env: Optional[Dict[str, str]] = None) -> Optional[Tuple[str, str, str]]:
    """Return (endpoint_url, api_key, model) or None if DEEPSEEK_API_KEY is unset."""
    cfg = env if env is not None else os.environ
    ds_key = (cfg.get("DEEPSEEK_API_KEY") or "").strip()
    if not ds_key:
        return None
    base = (cfg.get("DEEPSEEK_BASE_URL") or DEFAULT_DEEPSEEK_URL).strip()
    model = (cfg.get("DEEPSEEK_MODEL") or DEFAULT_DEEPSEEK_MODEL).strip()
    if "deepseek" not in model.lower():
        model = DEFAULT_DEEPSEEK_MODEL
    return normalize_chat_endpoint(base), ds_key, model


def chat_json(
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
    max_tokens: int = 500,
    timeout: int = 25,
    env: Optional[Dict[str, str]] = None,
) -> Optional[dict]:
    """Call official DeepSeek API and parse a JSON object response. Returns None on skip/failure."""
    resolved = resolve_deepseek_config(env)
    if not resolved:
        return None
    endpoint, api_key, model = resolved

    models_to_try = [model]
    if model == DEFAULT_DEEPSEEK_MODEL:
        models_to_try.append("deepseek-chat")

    for cand_model in models_to_try:
        payload = json.dumps({
            "model": cand_model,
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
                parsed["_model"] = body.get("model") or cand_model
                return parsed
        except urllib.error.HTTPError as e:
            if e.code == 400 and cand_model != models_to_try[-1]:
                continue
            print(f"[INFO] DeepSeek API call skipped cleanly (HTTPError {e.code} on {cand_model})")
            return None
        except Exception as e:
            print(f"[INFO] DeepSeek API call skipped cleanly ({type(e).__name__}: {e})")
            return None
    return None
