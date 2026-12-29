#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 38 移植：A 股严格样本内（Strict-IS）在线 HRP / ERC 元配置器。

输入：dashboard/data/shadow_race_cn.json 中 29 条策略 2017-07..2026-12 的月度回测净值（bt_nav_points）。
方法：每个月末只用"截至当月"的过去 36 个月收益估计协方差 → 得到下月权重（严格零前视），
      换手按 20 bps 单边成本扣除（ETF 免印花税，策略本身已扣交易成本，此处只计元层调仓成本）。
对比：等权、逆波动、ERC（等风险贡献）、HRP（层次风险平价）、样本内最优单策略。
样本切分：IS = 2017-07..2021-12；OOS（盲测）= 2022-01..2026-12（含 2022–2024 A 股大回撤）。

重要局限（诚实披露）：
  - 29 条策略本身是在全历史上设计/挑选出来的，月度净值存在策略层面的选择偏差，OOS 不是真正"未见过"的数据；
  - 月频只有 ~113 个观测，夏普估计误差约 ±0.3；
输出：dashboard/data/meta_allocator_cn.json + docs/PHASE38_CN_META_ALLOCATOR_REPORT.md
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd
try:
    from scipy.cluster.hierarchy import linkage, leaves_list
    from scipy.spatial.distance import squareform
    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "dashboard" / "data" / "shadow_race_cn.json"
OUT = ROOT / "dashboard" / "data" / "meta_allocator_cn.json"
REPORT = ROOT / "docs" / "PHASE38_CN_META_ALLOCATOR_REPORT.md"
BJ_TZ = timezone(timedelta(hours=8))
RF_ANN = 0.018
LOOKBACK = 36
COST_ONEWAY = 0.0020
IS_END = "2021-12-31"


def load_monthly_returns(src: Path = SRC) -> pd.DataFrame:
    sr = json.loads(src.read_text(encoding="utf-8"))
    cols = {}
    for s in sr.get("strategies") or []:
        pts = s.get("bt_nav_points") or []
        if len(pts) < 24:
            continue
        ser = pd.Series({p["date"]: float(p["nav"]) for p in pts}).sort_index()
        cols[s["id"]] = ser
    nav = pd.DataFrame(cols).sort_index().ffill()
    return nav.pct_change().iloc[1:].dropna(how="all").fillna(0.0)


def _inv_vol(cov: np.ndarray) -> np.ndarray:
    iv = 1.0 / np.sqrt(np.clip(np.diag(cov), 1e-12, None))
    return iv / iv.sum()


def _erc(cov: np.ndarray, iters: int = 500) -> np.ndarray:
    n = cov.shape[0]
    w = _inv_vol(cov)
    for _ in range(iters):
        rc = w * (cov @ w)
        target = rc.sum() / n
        w = w * (target / np.clip(rc, 1e-16, None)) ** 0.5
        w = w / w.sum()
    return w


def _pure_numpy_single_linkage_order(dist: np.ndarray) -> List[int]:
    """Pure-NumPy single-linkage hierarchical seriation (exact fallback when scipy is absent)."""
    n = dist.shape[0]
    if n <= 2:
        return list(range(n))
    clusters: Dict[int, List[int]] = {i: [i] for i in range(n)}
    dmat = dist.astype(float).copy()
    np.fill_diagonal(dmat, np.inf)
    active = list(range(n))
    next_id = n
    # Maintain pairwise minimum cluster distances
    cdist: Dict[tuple, float] = {}
    for i in range(n):
        for j in range(i + 1, n):
            cdist[(i, j)] = float(dmat[i, j])
    while len(active) > 1:
        best_pair = None
        best_val = np.inf
        for idx_a in range(len(active)):
            a = active[idx_a]
            for idx_b in range(idx_a + 1, len(active)):
                b = active[idx_b]
                k = (a, b) if a < b else (b, a)
                v = cdist.get(k, np.inf)
                if v < best_val:
                    best_val = v
                    best_pair = (a, b)
        a, b = best_pair  # type: ignore[misc]
        merged = clusters.pop(a) + clusters.pop(b)
        active.remove(a)
        active.remove(b)
        for other in active:
            ka = (a, other) if a < other else (other, a)
            kb = (b, other) if b < other else (other, b)
            cdist[(other, next_id)] = min(cdist.get(ka, np.inf), cdist.get(kb, np.inf))
        clusters[next_id] = merged
        active.append(next_id)
        next_id += 1
    return clusters[active[0]]


def _hrp(cov: np.ndarray) -> np.ndarray:
    sd = np.sqrt(np.clip(np.diag(cov), 1e-12, None))
    corr = np.clip(cov / np.outer(sd, sd), -1.0, 1.0)
    dist = np.sqrt(np.clip(0.5 * (1.0 - corr), 0.0, None))
    np.fill_diagonal(dist, 0.0)
    if _HAS_SCIPY:
        order = list(leaves_list(linkage(squareform(dist, checks=False), method="single")))
    else:
        order = _pure_numpy_single_linkage_order(dist)
    w = np.ones(len(order))

    def _cvar(idx: List[int]) -> float:
        sub = cov[np.ix_(idx, idx)]
        ivp = _inv_vol(sub)
        return float(ivp @ sub @ ivp)

    clusters = [order]
    while clusters:
        nxt = []
        for c in clusters:
            if len(c) <= 1:
                continue
            h = len(c) // 2
            a, b = c[:h], c[h:]
            va, vb = _cvar(a), _cvar(b)
            alpha = 1.0 - va / (va + vb)
            w[a] *= alpha
            w[b] *= 1.0 - alpha
            nxt += [a, b]
        clusters = nxt
    return w / w.sum()


def run_online(rets: pd.DataFrame, method: str) -> pd.Series:
    """严格在线：t 月的权重只用 [t-LOOKBACK, t-1] 的收益估计，作用于 t 月收益。"""
    out = {}
    w_prev = np.zeros(rets.shape[1])
    vals = rets.values
    for t in range(LOOKBACK, len(rets)):
        win = vals[t - LOOKBACK:t]
        cov = np.cov(win, rowvar=False) + np.eye(win.shape[1]) * 1e-8
        if method == "EQUAL":
            w = np.ones(win.shape[1]) / win.shape[1]
        elif method == "INV_VOL":
            w = _inv_vol(cov)
        elif method == "ERC":
            w = _erc(cov)
        else:
            w = _hrp(cov)
        turnover = 0.5 * np.abs(w - w_prev).sum() if w_prev.sum() > 0 else 0.5
        r = float(vals[t] @ w) - 2.0 * turnover * COST_ONEWAY
        out[rets.index[t]] = r
        # 月内漂移后的实际持仓
        drift = w * (1.0 + vals[t])
        w_prev = drift / drift.sum()
    return pd.Series(out)


def stats(r: pd.Series) -> Dict[str, float]:
    if len(r) < 6:
        return {"n_months": int(len(r))}
    ex = r - RF_ANN / 12.0
    sd = float(r.std(ddof=1))
    nav = (1.0 + r).cumprod()
    mdd = float((nav / nav.cummax() - 1.0).min())
    cagr = float(nav.iloc[-1] ** (12.0 / len(r)) - 1.0)
    dn = r[r < 0]
    sortino = float(ex.mean() / dn.std(ddof=1) * math.sqrt(12)) if len(dn) > 2 else None
    q = r.quantile(0.05)
    return {
        "n_months": int(len(r)),
        "cagr_pct": round(cagr * 100, 2),
        "ann_vol_pct": round(sd * math.sqrt(12) * 100, 2),
        "sharpe": round(float(ex.mean() / sd * math.sqrt(12)), 3) if sd > 0 else 0.0,
        "sortino": None if sortino is None else round(sortino, 3),
        "max_dd_pct": round(mdd * 100, 2),
        "cvar95_month_pct": round(float(r[r <= q].mean()) * 100, 2),
    }


def main() -> Dict:
    rets = load_monthly_returns()
    results = {}
    for m in ("EQUAL", "INV_VOL", "ERC", "HRP"):
        s = run_online(rets, m)
        results[f"META_{m}"] = s
    # 样本内最优单策略（只用 IS 选，然后 OOS 盲测）
    is_part = rets.loc[:IS_END].iloc[LOOKBACK:]
    is_sharpes = {c: stats(is_part[c]).get("sharpe", -9) for c in rets.columns}
    best = max(is_sharpes, key=is_sharpes.get)
    results[f"BEST_IS_SINGLE[{best}]"] = rets[best].iloc[LOOKBACK:]

    rows = []
    for k, s in results.items():
        rows.append({
            "id": k,
            "is": stats(s.loc[:IS_END]),
            "oos": stats(s.loc[IS_END:].iloc[1:] if IS_END in s.index else s.loc[s.index > IS_END]),
            "full": stats(s),
        })
    rows.sort(key=lambda x: -(x["oos"].get("sharpe") or -9))
    # 最新一期 HRP 权重（用于看板展示）
    cov = np.cov(rets.values[-LOOKBACK:], rowvar=False) + np.eye(rets.shape[1]) * 1e-8
    w_hrp = _hrp(cov)
    w_erc = _erc(cov)
    latest = sorted(
        [{"strategy": c, "hrp_weight_pct": round(float(a) * 100, 2), "erc_weight_pct": round(float(b) * 100, 2)}
         for c, a, b in zip(rets.columns, w_hrp, w_erc)],
        key=lambda x: -x["hrp_weight_pct"],
    )
    payload = {
        "schema": "meta_allocator_cn.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "n_strategies": int(rets.shape[1]),
        "span": f"{rets.index[0]}..{rets.index[-1]}",
        "lookback_months": LOOKBACK,
        "cost_bps_oneway_meta": COST_ONEWAY * 1e4,
        "is_end": IS_END,
        "research_only": True,
        "caveats_zh": [
            "29 条底层策略本身在全历史上设计挑选，OOS 存在策略层选择偏差，不是真正盲测。",
            "月频约 113 个观测，夏普估计标准误约 ±0.3，差距小于 0.3 不具统计意义。",
            "仅研究展示，不改动 A_DIVIDEND_DEF 主策略与 CN-500000-001 账本。",
        ],
        "leaderboard": rows,
        "latest_weights_top10": latest[:10],
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Phase 38（A 股移植）：严格在线 HRP / ERC 策略元配置器",
        "",
        f"生成时间：{payload['generated_at']} · 数据：{payload['n_strategies']} 条策略月度回测净值 {payload['span']} · 回看 {LOOKBACK} 个月 · 元层调仓单边 20 bps",
        "",
        "| 组合 | IS 夏普 | IS CAGR | OOS 夏普 | OOS CAGR | OOS 最大回撤 | OOS Sortino | OOS 月 CVaR95 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        i, o = r["is"], r["oos"]
        lines.append(f"| {r['id']} | {i.get('sharpe')} | {i.get('cagr_pct')}% | **{o.get('sharpe')}** | {o.get('cagr_pct')}% | {o.get('max_dd_pct')}% | {o.get('sortino')} | {o.get('cvar95_month_pct')}% |")
    lines += ["", "## 最新一期权重（前 10）", "", "| 策略 | HRP 权重 | ERC 权重 |", "|---|---:|---:|"]
    lines += [f"| {x['strategy']} | {x['hrp_weight_pct']}% | {x['erc_weight_pct']}% |" for x in latest[:10]]
    lines += ["", "## 局限", ""] + [f"- {c}" for c in payload["caveats_zh"]]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for r in rows:
        print(f"{r['id']:42s} IS_SR={r['is'].get('sharpe')} OOS_SR={r['oos'].get('sharpe')} OOS_CAGR={r['oos'].get('cagr_pct')}% OOS_MDD={r['oos'].get('max_dd_pct')}%")
    return payload


if __name__ == "__main__":
    main()
