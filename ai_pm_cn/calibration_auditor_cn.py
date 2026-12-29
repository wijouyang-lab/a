#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI Confidence Calibration & Brier Score Auditor (`calibration_auditor_cn.py`).

Audits whether AI contestants in `ai_arena_cn.json` (or explicit verdict history) are
overconfident relative to their realized outperformance vs the frozen baseline strategy.

Metrics:
  - Brier Score = mean((confidence - outcome)^2)   [0.0 = perfect, 0.25 = coin flip]
  - Calibration Gap = mean(confidence) - mean(outcome)
  - Expected Calibration Error (ECE) across 3 confidence buckets ([0.5-0.7), [0.7-0.85), [0.85-1.0])
  - Auto-tightened `recommended_min_confidence` when overconfidence gap > 0.15 and sample >= 5.

Output: `dashboard/data/ai_calibration_cn.json`
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BJ_TZ = timezone(timedelta(hours=8))
DATA_DIR = ROOT / "dashboard" / "data"
ARENA_JSON = DATA_DIR / "ai_arena_cn.json"
OUT_JSON = DATA_DIR / "ai_calibration_cn.json"
BASE_MIN_CONF = 0.60


def compute_brier_and_calibration(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute Brier score, calibration gap, ECE, and recommended confidence threshold."""
    clean = []
    for s in samples:
        try:
            c = float(s["confidence"])
            y = 1.0 if float(s["outcome"]) >= 0.5 else 0.0
            if math.isfinite(c):
                clean.append((max(0.0, min(1.0, c)), y))
        except Exception:
            continue

    n = len(clean)
    if n == 0:
        return {
            "sample_count": 0,
            "brier_score": None,
            "mean_confidence": None,
            "realized_hit_rate": None,
            "overconfidence_gap": None,
            "ece": None,
            "status": "WARMING_UP",
            "status_zh": "样本积累中（待外部 AI 赛马累计 ≥5 笔有效决议）",
            "recommended_min_confidence": BASE_MIN_CONF,
            "buckets": [],
        }

    brier = sum((c - y) ** 2 for c, y in clean) / n
    mean_c = sum(c for c, _ in clean) / n
    hit_rate = sum(y for _, y in clean) / n
    gap = mean_c - hit_rate

    edges = [(0.0, 0.70, "<70%"), (0.70, 0.85, "70–85%"), (0.85, 1.01, "≥85%")]
    buckets = []
    ece = 0.0
    for lo, hi, lbl in edges:
        sub = [(c, y) for c, y in clean if lo <= c < hi]
        if not sub:
            continue
        bc = sum(c for c, _ in sub) / len(sub)
        by = sum(y for _, y in sub) / len(sub)
        ece += (len(sub) / n) * abs(bc - by)
        buckets.append({
            "bucket": lbl,
            "count": len(sub),
            "avg_confidence": round(bc, 3),
            "realized_hit_rate": round(by, 3),
            "gap": round(bc - by, 3),
        })

    rec_min = BASE_MIN_CONF
    if n < 5:
        status = "WARMING_UP"
        status_zh = f"低样本观察期（当前 {n} 条，满 5 条启用自动收紧门槛）"
    elif gap > 0.15 or brier > 0.30:
        rec_min = min(0.80, round(BASE_MIN_CONF + min(0.20, max(0.05, gap * 0.6)), 2))
        status = "OVERCONFIDENT_TIGHTEN"
        status_zh = f"检测到过度自信（差距 +{gap*100:.1f}pp，Brier {brier:.3f}），建议收紧门槛至 {rec_min:.2f}"
    else:
        status = "CALIBRATED_OK"
        status_zh = f"校准良好（Brier {brier:.3f}，ECE {ece:.3f}），维持默认门槛 {BASE_MIN_CONF:.2f}"

    return {
        "sample_count": n,
        "brier_score": round(brier, 4),
        "mean_confidence": round(mean_c, 4),
        "realized_hit_rate": round(hit_rate, 4),
        "overconfidence_gap": round(gap, 4),
        "ece": round(ece, 4),
        "status": status,
        "status_zh": status_zh,
        "recommended_min_confidence": rec_min,
        "buckets": buckets,
    }


def run_calibration_audit_cn(
    arena_path: Path = ARENA_JSON,
    out_path: Path = OUT_JSON,
) -> Dict[str, Any]:
    arena = {}
    if arena_path.exists():
        try:
            arena = json.loads(arena_path.read_text(encoding="utf-8"))
        except Exception:
            arena = {}

    contestants = arena.get("contestants") or {}
    base_ret = 0.0
    for cid, c in contestants.items():
        if cid.startswith("BASELINE_"):
            base_ret = (float(c.get("nav_cny") or 500000.0) / 500000.0 - 1.0) * 100.0
            break

    samples: List[Dict[str, Any]] = []
    for cid, c in contestants.items():
        if cid.startswith("BASELINE_"):
            continue
        hist = c.get("history") or []
        if isinstance(hist, list) and hist:
            for h in hist:
                conf = h.get("confidence")
                if conf is None:
                    continue
                ret_h = float(h.get("return_pct") or 0.0)
                samples.append({"contestant": cid, "confidence": float(conf), "outcome": 1.0 if ret_h >= base_ret else 0.0})
        elif c.get("last_confidence") is not None:
            ret_c = (float(c.get("nav_cny") or 500000.0) / 500000.0 - 1.0) * 100.0
            samples.append({
                "contestant": cid,
                "confidence": float(c["last_confidence"]),
                "outcome": 1.0 if (ret_c >= base_ret and bool(c.get("last_passed", True))) else 0.0,
            })

    metrics = compute_brier_and_calibration(samples)
    payload = {
        "schema_version": "cn_ai_calibration.v1",
        "updated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "baseline_return_pct": round(base_ret, 2),
        **metrics,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


def main() -> int:
    res = run_calibration_audit_cn()
    print(f"[Calibration Auditor CN] samples={res['sample_count']} status={res['status']} brier={res['brier_score']} min_conf={res['recommended_min_confidence']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
