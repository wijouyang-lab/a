#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A 股版「自我进化」AI 策略手册（Playbook Memory），移植自美股 ai_pm/playbook_memory.py。

三层结构：
  1. HARD_SAFETY_CAGE_CN  —— 不可变物理红线（1.0x 零杠杆、T+1、涨跌停不追不砍、禁 ST/北交所、个股 -12% 硬止损底线等），AI 永远无法放松。
  2. SAFE_PARAM_BOUNDS_CN —— AI 允许"学习调整"的战术旋钮，每次都被确定性 clamp 回区间。
  3. lessons / evolution_history —— 可 Git 审计的经验条目与每次参数变化 diff。

只写 dashboard/data/ai_playbook_memory_cn.json，绝不修改 CN-500000-001 主账本。
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "dashboard" / "data"
PLAYBOOK_JSON_CN = DATA_DIR / "ai_playbook_memory_cn.json"
BJ_TZ = timezone(timedelta(hours=8))

HARD_SAFETY_CAGE_CN: Dict[str, Any] = {
    "max_gross_exposure": 0.98,
    "max_single_stock_weight": 0.10,
    "max_single_etf_weight": 0.35,
    "max_sector_weight": 0.25,
    "stock_hard_stop_floor_pct": -12.0,
    "etf_hard_stop_floor_pct": -8.0,
    "t_plus_1_settlement": True,
    "no_buy_at_limit_up": True,
    "defer_sell_at_limit_down": True,
    "st_delisting_bj_forbidden": True,
    "qdii_premium_new_buy_block_pct": 8.0,
    "shorting_and_margin_forbidden": True,
    "never_mutates_cn_500000_001": True,
}

SAFE_PARAM_BOUNDS_CN: Dict[str, Tuple[float, float]] = {
    "stock_stop_tighten_trigger_pct": (12.0, 40.0),   # 浮盈达到多少开始收紧移动止损
    "tightened_stop_pct": (-8.0, -4.0),               # 收紧后的止损（始终比 -12% 硬底线更紧）
    "partial_profit_trim_pct": (15.0, 45.0),          # 部分止盈比例
    "breadth_scout_gate": (0.50, 0.70),               # 全市场 50 日线上方占比，达到才允许右侧侦察
    "policy_pulse_scout_gate": (55.0, 85.0),          # 政策脉冲分门槛
    "right_side_scout_max_pct": (0.05, 0.20),         # 右侧主题 ETF 侦察仓上限
    "defensive_shift_max_pct": (0.10, 0.35),          # 危机共振时向国债/黄金的最大主动防守挪仓
}

DEFAULT_PARAMS_CN: Dict[str, Any] = {
    "stock_stop_tighten_trigger_pct": 20.0,
    "tightened_stop_pct": -6.0,
    "partial_profit_trim_pct": 30.0,
    "breadth_scout_gate": 0.58,
    "policy_pulse_scout_gate": 65.0,
    "right_side_scout_max_pct": 0.12,
    "defensive_shift_max_pct": 0.20,
    "announcement_veto_sensitivity": "BALANCED",   # CONSERVATIVE | BALANCED | STRICT
}

INITIAL_LESSONS_CN: List[Dict[str, Any]] = [
    {
        "id": "CN-L001", "category": "T_PLUS_1",
        "rule_zh": "当日买入的股票/ETF 当日不可卖出（T+1）；任何止损信号只能在下一交易日开盘执行，因此新开仓日的止损价按次日可执行价设计。",
        "confidence": 0.95, "status": "ACTIVE",
    },
    {
        "id": "CN-L002", "category": "PRICE_LIMIT",
        "rule_zh": "一字涨停不追买；一字跌停无法卖出时止损顺延至下一个可成交交易日，绝不在回测里假装能以跌停价成交。主板 ±10%、创业板/科创板 ±20%、ST ±5%。",
        "confidence": 0.93, "status": "ACTIVE",
    },
    {
        "id": "CN-L003", "category": "RIGHT_SIDE_RECOVERY",
        "rule_zh": "沪深300 仍在年线下方时只允许用主题 ETF（非个股、非高溢价 QDII）做右侧侦察，且需全市场宽度与政策脉冲同时过门槛；侦察仓不超过 12%。",
        "confidence": 0.80, "status": "ACTIVE",
    },
    {
        "id": "CN-L004", "category": "ANNOUNCEMENT_VETO",
        "rule_zh": "持仓个股出现减持、立案调查、ST 风险提示、业绩大幅预亏等巨潮公告关键词时，AI 只能减仓或否决新买入，不能借公告加仓。",
        "confidence": 0.85, "status": "ACTIVE",
    },
]


def _atomic_write(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def clamp_params_cn(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """确定性地把每个可学习参数 clamp 回 SAFE_PARAM_BOUNDS_CN 区间。"""
    out = dict(DEFAULT_PARAMS_CN)
    notes: List[str] = []
    for k, (lo, hi) in SAFE_PARAM_BOUNDS_CN.items():
        if k in raw:
            try:
                v = float(raw[k])
            except Exception:
                notes.append(f"INVALID {k} -> default {out[k]}")
                continue
            c = max(lo, min(hi, v))
            if abs(c - v) > 1e-9:
                notes.append(f"CLAMPED {k}: {v:.4f} -> {c:.4f} [{lo}, {hi}]")
            out[k] = round(c, 4)
    sens = str(raw.get("announcement_veto_sensitivity") or out["announcement_veto_sensitivity"]).upper()
    if sens in {"CONSERVATIVE", "BALANCED", "STRICT"}:
        out["announcement_veto_sensitivity"] = sens
    return out, notes


def load_or_init_playbook_cn(path: Path = PLAYBOOK_JSON_CN) -> Dict[str, Any]:
    if path.exists():
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("schema") == "ai_playbook_memory_cn.v1":
                d["active_params"], _ = clamp_params_cn(d.get("active_params") or {})
                d["hard_safety_cage"] = dict(HARD_SAFETY_CAGE_CN)  # 红线每次强制覆盖，防止被手改放松
                return d
        except Exception:
            pass
    now = datetime.now(BJ_TZ).replace(microsecond=0).isoformat()
    return {
        "schema": "ai_playbook_memory_cn.v1",
        "version": 1,
        "updated_at": now,
        "last_reflection_date": None,
        "hard_safety_cage": dict(HARD_SAFETY_CAGE_CN),
        "safe_param_bounds": {k: [lo, hi] for k, (lo, hi) in SAFE_PARAM_BOUNDS_CN.items()},
        "active_params": dict(DEFAULT_PARAMS_CN),
        "lessons": [dict(x, created_date=now[:10]) for x in INITIAL_LESSONS_CN],
        "evolution_history": [{"version": 1, "date": now[:10], "diff": {}, "reason_zh": "初始化 A 股自我进化手册 v1"}],
    }


def reflect_and_evolve_cn(
    playbook: Dict[str, Any],
    asof_date: str,
    scout_theme_ret20_pct: float | None,
    baseline_ret20_pct: float | None,
    max_step: float = 0.02,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """每日复盘（Reflexion）：若"本可侦察的主题 ETF"近 20 日跑赢主策略，则小步放宽侦察上限；跑输则收紧。

    - 每天最多改动一次（同一 asof_date 重复运行幂等）。
    - 每次最多移动 max_step（2 个百分点），并 clamp 回安全区间。
    """
    if playbook.get("last_reflection_date") == asof_date:
        return playbook, {}
    if scout_theme_ret20_pct is None or baseline_ret20_pct is None:
        playbook["last_reflection_date"] = asof_date
        return playbook, {}
    params = dict(playbook.get("active_params") or DEFAULT_PARAMS_CN)
    edge = float(scout_theme_ret20_pct) - float(baseline_ret20_pct)
    old = float(params.get("right_side_scout_max_pct", DEFAULT_PARAMS_CN["right_side_scout_max_pct"]))
    step = max(-max_step, min(max_step, edge / 100.0 * 0.5))
    raw = dict(params, right_side_scout_max_pct=old + step)
    new_params, notes = clamp_params_cn(raw)
    diff: Dict[str, Any] = {}
    if abs(new_params["right_side_scout_max_pct"] - old) > 1e-6:
        diff["right_side_scout_max_pct"] = [round(old, 4), new_params["right_side_scout_max_pct"]]
        playbook["version"] = int(playbook.get("version", 1)) + 1
        playbook.setdefault("evolution_history", []).append({
            "version": playbook["version"],
            "date": asof_date,
            "diff": diff,
            "clamp_notes": notes,
            "reason_zh": f"复盘：主题 ETF 近20日 {scout_theme_ret20_pct:+.2f}% vs 主策略 {baseline_ret20_pct:+.2f}%（差 {edge:+.2f}pp），侦察上限小步调整。",
        })
        playbook["evolution_history"] = playbook["evolution_history"][-60:]
    playbook["active_params"] = new_params
    playbook["last_reflection_date"] = asof_date
    playbook["updated_at"] = datetime.now(BJ_TZ).replace(microsecond=0).isoformat()
    return playbook, diff


def save_playbook_cn(playbook: Dict[str, Any], path: Path = PLAYBOOK_JSON_CN) -> None:
    playbook["hard_safety_cage"] = dict(HARD_SAFETY_CAGE_CN)
    _atomic_write(path, playbook)
