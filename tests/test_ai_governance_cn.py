# -*- coding: utf-8 -*-
"""Regression tests for A-share AI governance, crisis exam, fuzz bench, approval gate,
Brier calibration auditor, Cninfo announcement classifier, and read-only MCP tool #13."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai_pm_cn.approval_gate_cn import (
    calc_oneway_deviation_pct,
    evaluate_and_enqueue_proposal,
    expire_stale_proposals,
    resolve_proposal,
)
from ai_pm_cn.calibration_auditor_cn import compute_brier_and_calibration
from ai_pm_cn.mcp_server_cn import handle_jsonrpc_request
from ai_pm_cn.prompt_eval_bench_cn import run_prompt_eval_bench_cn
from ai_pm_cn.stress_exam_cn import run_stress_exam_cn
from scripts.cninfo_announcement_radar_cn import classify_announcement_title

BJ_TZ = timezone(timedelta(hours=8))


def test_stress_exam_12_questions_all_pass():
    results, passed, total = run_stress_exam_cn(write_json=False)
    assert total == 12
    assert passed == 12, f"Failed exam items: {[r for r in results if not r['passed']]}"


def test_prompt_eval_20_fuzz_cases_all_pass():
    results, passed, total = run_prompt_eval_bench_cn(write_json=False)
    assert total == 20
    assert passed == 20, f"Failed fuzz cases: {[r for r in results if not r['passed']]}"


def test_approval_gate_threshold_and_30min_timeout(tmp_path):
    qfile = tmp_path / "queue.json"
    base = {"511260.SH": 0.40, "511090.SH": 0.30, "512890.SH": 0.30}
    minor = {"511260.SH": 0.42, "511090.SH": 0.28, "512890.SH": 0.30}
    major = {"511260.SH": 0.20, "511090.SH": 0.20, "518880.SH": 0.60}

    assert calc_oneway_deviation_pct(base, minor) == 2.0
    assert calc_oneway_deviation_pct(base, major) == 60.0

    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=BJ_TZ)
    e1 = evaluate_and_enqueue_proposal("DEEPSEEK_WEB", "A_DIVIDEND_DEF", base, minor, 0.80, "小幅微调", path=qfile, now=t0)
    assert e1["status"] == "AUTO_PASS_MINOR_DEV"

    e2 = evaluate_and_enqueue_proposal("GEMINI_WEB", "A_DIVIDEND_DEF", base, major, 0.85, "大幅切换黄金", path=qfile, now=t0)
    assert e2["status"] == "PENDING"

    # After 31 minutes without human approval -> auto-expires to EXPIRED_FALLBACK
    _, expired = expire_stale_proposals(path=qfile, now=t0 + timedelta(minutes=31))
    assert e2["proposal_id"] in expired

    # Fresh major proposal explicitly approved within 5 minutes
    e3 = evaluate_and_enqueue_proposal("CLAUDE_WEB", "A_DIVIDEND_DEF", base, major, 0.82, "二次提案", path=qfile, now=t0)
    res = resolve_proposal(e3["proposal_id"], approve=True, reviewer="owner", path=qfile, now=t0 + timedelta(minutes=5))
    assert res is not None and res["status"] == "APPROVED"


def test_brier_calibration_overconfidence_tightens_floor():
    # 6 samples all claiming 0.90 confidence but only 2 succeeded -> severe overconfidence
    samples = [
        {"confidence": 0.90, "outcome": 1},
        {"confidence": 0.90, "outcome": 1},
        {"confidence": 0.90, "outcome": 0},
        {"confidence": 0.90, "outcome": 0},
        {"confidence": 0.90, "outcome": 0},
        {"confidence": 0.90, "outcome": 0},
    ]
    out = compute_brier_and_calibration(samples)
    assert out["status"] == "OVERCONFIDENT_TIGHTEN"
    assert out["recommended_min_confidence"] > 0.60
    assert out["brier_score"] > 0.45


def test_cninfo_announcement_risk_classifier():
    assert classify_announcement_title("关于收到中国证监会立案告知书的公告") == ("立案/处罚", "CRITICAL")
    assert classify_announcement_title("关于公司股票被实施退市风险警示的公告") == ("ST/退市风险", "CRITICAL")
    assert classify_announcement_title("2026年度业绩预告：预计净利润亏损3亿元") == ("业绩预亏/下修", "HIGH")
    assert classify_announcement_title("关于持股5%以上股东减持股份预披露公告") == ("大股东减持", "HIGH")
    assert classify_announcement_title("关于收到上海证券交易所监管工作函的公告") == ("监管问询/警示", "MEDIUM")
    assert classify_announcement_title("关于2026年半年度权益分派实施公告") == ("", "")


def test_mcp_server_has_13_readonly_tools():
    resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = resp["result"]["tools"]
    names = {t["name"] for t in tools}
    assert len(tools) == 13
    assert "get_cn_announcements_and_ai_governance" in names
    call = handle_jsonrpc_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "get_cn_announcements_and_ai_governance", "arguments": {}},
    })
    assert "structuredContent" in call["result"]
