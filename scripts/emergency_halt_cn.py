#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-Click Red Emergency Kill-Switch for A-Share AI Desk (`ai_halt_state_cn.json`).

Usage:
  python scripts/emergency_halt_cn.py --status
  python scripts/emergency_halt_cn.py --halt-ai --reason "市场极端波动人工急停"
  python scripts/emergency_halt_cn.py --resume
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HALT_FILE = ROOT / "ai_halt_state_cn.json"
BJ_TZ = timezone(timedelta(hours=8))


def read_state() -> dict:
    if HALT_FILE.exists():
        try:
            return json.loads(HALT_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"ai_halted": False, "all_halted": False, "reason": "", "updated_at": None}


def write_state(ai_halted: bool, all_halted: bool, reason: str) -> dict:
    st = {
        "ai_halted": bool(ai_halted),
        "all_halted": bool(all_halted),
        "reason": str(reason or "").strip(),
        "updated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
    }
    HALT_FILE.write_text(json.dumps(st, indent=2, ensure_ascii=False), encoding="utf-8")
    return st


def main() -> int:
    ap = argparse.ArgumentParser(description="A-Share AI Emergency Halt Kill-Switch")
    ap.add_argument("--status", action="store_true", help="Show current halt status")
    ap.add_argument("--halt-ai", action="store_true", help="Engage AI-only emergency halt")
    ap.add_argument("--halt-all", action="store_true", help="Engage full emergency halt")
    ap.add_argument("--resume", action="store_true", help="Clear halt and resume normal operation")
    ap.add_argument("--reason", default="", help="Human reason for halt")
    args = ap.parse_args()

    if args.halt_all:
        st = write_state(True, True, args.reason or "人工触发全系统红色急停")
        print(f"[HALT-ALL] {json.dumps(st, ensure_ascii=False)}")
        return 0
    if args.halt_ai:
        st = write_state(True, False, args.reason or "人工触发 AI 沙盒急停")
        print(f"[HALT-AI] {json.dumps(st, ensure_ascii=False)}")
        return 0
    if args.resume:
        st = write_state(False, False, "")
        print(f"[RESUMED] {json.dumps(st, ensure_ascii=False)}")
        return 0

    st = read_state()
    flag = "🛑 HALTED" if (st.get("ai_halted") or st.get("all_halted")) else "🟢 NORMAL"
    print(f"[{flag}] {json.dumps(st, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
