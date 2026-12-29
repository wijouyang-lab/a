#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Human Secondary Approval Gate with 30-Min Auto-Fallback (`approval_gate_cn.py`).

Rule:
  - Any AI portfolio proposal whose 1-way deviation (L1 / 2) from the frozen baseline strategy
    exceeds `DEVIATION_THRESHOLD_PCT` (default 5.0%) MUST be queued for explicit human approval.
  - Pending proposals expire automatically after `TIMEOUT_MINUTES` (default 30 min) and safely
    fall back to the frozen baseline strategy (`A_DIVIDEND_DEF`).
  - Strictly read-only relative to `CN-500000-001` CSV files; only manages its own queue JSON.

Usage:
  python ai_pm_cn/approval_gate_cn.py --status
  python ai_pm_cn/approval_gate_cn.py --approve <proposal_id> --reviewer "owner"
  python ai_pm_cn/approval_gate_cn.py --reject <proposal_id> --reason "macro uncertain"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BJ_TZ = timezone(timedelta(hours=8))
QUEUE_JSON = ROOT / "dashboard" / "data" / "ai_approval_queue_cn.json"
DEVIATION_THRESHOLD_PCT = 5.0
TIMEOUT_MINUTES = 30


def calc_oneway_deviation_pct(
    baseline_weights: Dict[str, float],
    proposed_weights: Dict[str, float],
) -> float:
    keys = set(baseline_weights) | set(proposed_weights)
    l1 = sum(abs(float(proposed_weights.get(k, 0.0)) - float(baseline_weights.get(k, 0.0))) for k in keys)
    return round(l1 * 50.0, 2)


def _now_bj(now: Optional[datetime] = None) -> datetime:
    return (now or datetime.now(BJ_TZ)).astimezone(BJ_TZ).replace(microsecond=0)


def load_queue(path: Path = QUEUE_JSON) -> Dict[str, Any]:
    if path.exists():
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("items"), list):
                return d
        except Exception:
            pass
    return {
        "schema_version": "cn_approval_gate.v1",
        "deviation_threshold_pct": DEVIATION_THRESHOLD_PCT,
        "timeout_minutes": TIMEOUT_MINUTES,
        "updated_at": _now_bj().isoformat(),
        "items": [],
    }


def save_queue(q: Dict[str, Any], path: Path = QUEUE_JSON, now: Optional[datetime] = None) -> None:
    q["updated_at"] = _now_bj(now).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(q, indent=2, ensure_ascii=False), encoding="utf-8")


def expire_stale_proposals(
    path: Path = QUEUE_JSON,
    now: Optional[datetime] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Auto-expire pending items older than TIMEOUT_MINUTES -> fallback to baseline strategy."""
    cur = _now_bj(now)
    q = load_queue(path)
    expired_ids: List[str] = []
    for it in q["items"]:
        if it.get("status") != "PENDING":
            continue
        try:
            exp_at = datetime.fromisoformat(str(it["expires_at"]))
            if cur >= exp_at:
                it["status"] = "EXPIRED_FALLBACK"
                it["resolved_at"] = cur.isoformat()
                it["resolution_note"] = f"超过 {TIMEOUT_MINUTES} 分钟未人工审批，自动回退冻结主策略"
                expired_ids.append(it["proposal_id"])
        except Exception:
            continue
    save_queue(q, path, now=cur)
    return q, expired_ids


def evaluate_and_enqueue_proposal(
    model_id: str,
    baseline_strategy: str,
    baseline_weights: Dict[str, float],
    proposed_weights: Dict[str, float],
    confidence: float,
    thesis: str = "",
    path: Path = QUEUE_JSON,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Check if proposal needs human approval (>=5% deviation); enqueue if required."""
    cur = _now_bj(now)
    q, _ = expire_stale_proposals(path, now=cur)
    dev_pct = calc_oneway_deviation_pct(baseline_weights, proposed_weights)
    needs_approval = dev_pct >= DEVIATION_THRESHOLD_PCT

    raw_sig = f"{model_id}|{cur.isoformat()}|{json.dumps(proposed_weights, sort_keys=True)}"
    pid = "APR-" + hashlib.sha256(raw_sig.encode("utf-8")).hexdigest()[:10].upper()

    entry = {
        "proposal_id": pid,
        "model_id": model_id,
        "baseline_strategy": baseline_strategy,
        "deviation_oneway_pct": dev_pct,
        "confidence": round(float(confidence), 3),
        "thesis": str(thesis or "")[:240],
        "proposed_weights": {k: round(float(v), 4) for k, v in proposed_weights.items()},
        "status": "PENDING" if needs_approval else "AUTO_PASS_MINOR_DEV",
        "created_at": cur.isoformat(),
        "expires_at": (cur + timedelta(minutes=TIMEOUT_MINUTES)).isoformat(),
        "resolved_at": None if needs_approval else cur.isoformat(),
        "resolution_note": "等待人工二次确认（超时30分钟自动回退主策略）" if needs_approval else f"偏离 {dev_pct:.2f}% < {DEVIATION_THRESHOLD_PCT:.1f}% 免审放行",
    }
    q["items"] = [entry] + q["items"][:49]
    save_queue(q, path, now=cur)
    return entry


def resolve_proposal(
    proposal_id: str,
    approve: bool,
    reviewer: str = "owner",
    reason: str = "",
    path: Path = QUEUE_JSON,
    now: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    cur = _now_bj(now)
    q, _ = expire_stale_proposals(path, now=cur)
    target = None
    for it in q["items"]:
        if it.get("proposal_id") == proposal_id:
            target = it
            break
    if not target or target.get("status") != "PENDING":
        return target
    target["status"] = "APPROVED" if approve else "REJECTED"
    target["resolved_at"] = cur.isoformat()
    target["reviewer"] = reviewer
    target["resolution_note"] = reason or ("人工确认放行" if approve else "人工驳回，维持主策略")
    save_queue(q, path, now=cur)
    return target


def main() -> int:
    ap = argparse.ArgumentParser(description="A-Share AI Human Secondary Approval Gate")
    ap.add_argument("--status", action="store_true", help="Expire stale items and print queue summary")
    ap.add_argument("--approve", type=str, default="", help="Approve proposal ID")
    ap.add_argument("--reject", type=str, default="", help="Reject proposal ID")
    ap.add_argument("--reviewer", type=str, default="owner")
    ap.add_argument("--reason", type=str, default="")
    args = ap.parse_args()

    if args.approve:
        res = resolve_proposal(args.approve, approve=True, reviewer=args.reviewer, reason=args.reason)
        print(json.dumps(res or {"error": "proposal_not_found_or_closed"}, ensure_ascii=False, indent=2))
        return 0 if res else 1
    if args.reject:
        res = resolve_proposal(args.reject, approve=False, reviewer=args.reviewer, reason=args.reason)
        print(json.dumps(res or {"error": "proposal_not_found_or_closed"}, ensure_ascii=False, indent=2))
        return 0 if res else 1

    q, expired = expire_stale_proposals()
    pending = [x for x in q["items"] if x.get("status") == "PENDING"]
    print(f"[Approval Gate CN] total={len(q['items'])}, pending={len(pending)}, expired_now={len(expired)}, threshold={DEVIATION_THRESHOLD_PCT}%, timeout={TIMEOUT_MINUTES}m")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
