#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Optional Zero-Dependency Event Notifier for A-Share Quant Terminal.

Supports Feishu / DingTalk / Telegram / Discord / iOS Bark via GitHub Secrets.
Graceful no-op (always exits 0) when no notification secrets are configured.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent.parent


def detect_material_events(root: Path = ROOT) -> List[str]:
    events: List[str] = []
    dash_p = root / "dashboard" / "data" / "a_strategy.json"
    pol_p = root / "dashboard" / "data" / "policy_signal.json"

    if dash_p.exists():
        d = json.loads(dash_p.read_text(encoding="utf-8"))
        pend = [o for o in ((d.get("portfolio") or {}).get("pending_orders") or []) if o.get("status") == "PENDING_NEXT_OPEN"]
        if pend:
            syms = ", ".join(f"{o.get('side')} {o.get('ticker')}({o.get('name','')})" for o in pend[:6])
            events.append(f"📋 A股新挂单待下交易日开盘执行 ({len(pend)} 笔)：{syms}")
        th = (d.get("signals") or {}).get("thermometer") or {}
        if th.get("corr_gate_active"):
            events.append(f"🚨 A股隐含相关性危机门触发：{th.get('implied_corr_10d')} > 0.45（系统性共振防守）")

    if pol_p.exists():
        p = json.loads(pol_p.read_text(encoding="utf-8"))
        ps = float(p.get("policy_pulse_score") or 50.0)
        if ps >= 72.0:
            events.append(f"🏛️ 重磅利好政策脉冲触发：{ps}/100 ({p.get('stance_zh')})")
        elif ps <= 30.0:
            events.append(f"⚠️ 政策/外部风险预警：{ps}/100 ({p.get('stance_zh')})")

    return events


def dispatch_message(
    title: str,
    body: str,
    env: Optional[Dict[str, str]] = None,
    timeout: float = 10.0,
) -> List[str]:
    cfg = env if env is not None else os.environ
    sent: List[str] = []
    full_text = f"{title}\n{body}".strip()

    feishu = cfg.get("NOTIFY_FEISHU_WEBHOOK", "").strip()
    if feishu:
        try:
            r = requests.post(feishu, json={"msg_type": "text", "content": {"text": full_text}}, timeout=timeout)
            if r.status_code < 400:
                sent.append("feishu")
        except Exception:
            pass

    ding = cfg.get("NOTIFY_DINGTALK_WEBHOOK", "").strip()
    if ding:
        try:
            r = requests.post(ding, json={"msgtype": "text", "text": {"content": full_text}}, timeout=timeout)
            if r.status_code < 400:
                sent.append("dingtalk")
        except Exception:
            pass

    tg_tok = cfg.get("NOTIFY_TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = cfg.get("NOTIFY_TELEGRAM_CHAT_ID", "").strip()
    if tg_tok and tg_chat:
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{tg_tok}/sendMessage",
                json={"chat_id": tg_chat, "text": full_text, "disable_web_page_preview": True},
                timeout=timeout,
            )
            if r.status_code < 400:
                sent.append("telegram")
        except Exception:
            pass

    discord = cfg.get("NOTIFY_DISCORD_WEBHOOK", "").strip()
    if discord:
        try:
            r = requests.post(discord, json={"content": full_text[:1900]}, timeout=timeout)
            if r.status_code < 400:
                sent.append("discord")
        except Exception:
            pass

    bark = cfg.get("NOTIFY_BARK_URL", "").strip().rstrip("/")
    if bark:
        try:
            r = requests.get(f"{bark}/{quote(title)}/{quote(body[:400])}", timeout=timeout)
            if r.status_code < 400:
                sent.append("bark")
        except Exception:
            pass

    return sent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-events", action="store_true")
    args = ap.parse_args()
    if args.check_events:
        ev = detect_material_events(ROOT)
        if ev:
            sent = dispatch_message("🇨🇳 A股量化与政策终端提醒", "\n".join(ev))
            print(f"[Notify] {len(ev)} events detected; sent={sent}")
        else:
            print("[Notify] No material events; silent exit.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
