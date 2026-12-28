# -*- coding: utf-8 -*-
"""A 股自我进化 AI CIO / Playbook / 元配置器的回归测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai_pm_cn import playbook_memory_cn as pbm
from ai_pm_cn import evolving_cio_cn as cio
from scripts import research_meta_allocator_cn as meta


def test_clamp_never_loosens_hard_cage():
    p, notes = pbm.clamp_params_cn({"tightened_stop_pct": -30.0, "right_side_scout_max_pct": 0.9})
    assert p["tightened_stop_pct"] == -8.0
    assert p["right_side_scout_max_pct"] == 0.20
    assert len(notes) == 2
    assert pbm.HARD_SAFETY_CAGE_CN["stock_hard_stop_floor_pct"] == -12.0


def test_reflection_is_bounded_and_idempotent():
    pb = pbm.load_or_init_playbook_cn(path=Path("__nonexistent__.json"))
    pb, diff = pbm.reflect_and_evolve_cn(pb, "2026-12-25", scout_theme_ret20_pct=50.0, baseline_ret20_pct=0.0)
    assert diff and abs(diff["right_side_scout_max_pct"][1] - 0.14) < 1e-9  # 单步最多 +2pp
    v = pb["version"]
    pb, diff2 = pbm.reflect_and_evolve_cn(pb, "2026-12-25", 50.0, 0.0)
    assert diff2 == {} and pb["version"] == v


def test_dynamic_stops_t1_t0_and_limit_down():
    params = dict(pbm.DEFAULT_PARAMS_CN)
    pos = [
        {"ticker": "600519.SH", "name": "贵州茅台", "is_etf": False, "unrealized_pnl_pct": 25.0, "last_price": 1500.0, "entry_date": "2026-12-25"},
        {"ticker": "300750.SZ", "name": "宁德时代", "is_etf": False, "unrealized_pnl_pct": -5.0, "last_price": 200.0, "entry_date": "2026-11-01"},
        {"ticker": "511260.SH", "name": "十年国债ETF", "is_etf": True, "unrealized_pnl_pct": 0.0, "last_price": 134.0, "entry_date": "2026-12-25"},
    ]
    out = {r["ticker"]: r for r in cio.evaluate_dynamic_stops_cn(pos, params, "2026-12-25", {"300750.SZ": -19.95})}
    assert out["600519.SH"]["t1_locked"] is True
    assert out["600519.SH"]["action"] == "PARTIAL_TAKE_PROFIT_AND_TIGHTEN"
    assert out["600519.SH"]["dynamic_stop_pct"] >= -12.0
    assert out["300750.SZ"]["limit_pct"] == 20.0 and out["300750.SZ"]["at_limit_down"] is True
    assert out["511260.SH"]["t1_locked"] is False  # 债券 ETF T+0


def test_meta_allocator_hrp_erc_weights_valid():
    rng = np.random.default_rng(0)
    cov = np.cov(rng.normal(0, 0.02, size=(60, 6)), rowvar=False)
    for w in (meta._hrp(cov), meta._erc(cov), meta._inv_vol(cov)):
        assert abs(w.sum() - 1.0) < 1e-9 and (w >= 0).all()


def test_meta_allocator_is_strictly_online():
    idx = [f"2020-{m:02d}-28" for m in range(1, 13)] + [f"2021-{m:02d}-28" for m in range(1, 13)] + \
          [f"2022-{m:02d}-28" for m in range(1, 13)] + [f"2023-{m:02d}-28" for m in range(1, 13)]
    rets = pd.DataFrame(np.random.default_rng(1).normal(0.005, 0.02, size=(48, 3)), index=idx, columns=list("ABC"))
    s1 = meta.run_online(rets, "HRP")
    rets2 = rets.copy()
    rets2.iloc[-1] = 0.5  # 篡改最后一个月：之前所有月份结果必须完全不变（零前视）
    s2 = meta.run_online(rets2, "HRP")
    assert np.allclose(s1.iloc[:-1].values, s2.iloc[:-1].values)
