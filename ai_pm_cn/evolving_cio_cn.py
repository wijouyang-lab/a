#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI_CIO_DYNAMIC_CN —— A 股有界自我进化 AI 影子 CIO（移植自美股 ai_pm/evolving_cio.py）。

流程：读 Playbook → 读主策略持仓/温度计/政策脉冲/价格 → 生成
  a) 每个持仓的动态止损（含 T+1 锁定、跌停顺延、-12%/-8% 硬底线）
  b) 右侧主题 ETF 侦察仓（宽度 + 政策脉冲 + 无危机门 三重门槛）
  c) 交给 ai_pm_cn/risk_envelope.py 的 10 道硬风控笼裁决
  d) 每日复盘进化 Playbook
输出 dashboard/data/ai_cio_dynamic_cn.json。只读主账本，绝不下单、绝不修改 CN-500000-001。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_universe as au
from ai_pm_cn.playbook_memory_cn import (
    HARD_SAFETY_CAGE_CN,
    load_or_init_playbook_cn,
    reflect_and_evolve_cn,
    save_playbook_cn,
)
from ai_pm_cn.risk_envelope import AIDecisionProposalCN, DEFENSIVE_CN_ETFS, evaluate_ai_proposal_cn

DATA_DIR = ROOT / "dashboard" / "data"
PRICE_CSV = ROOT / "quant_price_history_cn.csv"
OUT_JSON = DATA_DIR / "ai_cio_dynamic_cn.json"
BJ_TZ = timezone(timedelta(hours=8))


def _load(p: Path) -> Dict[str, Any]:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


# 交易所规则：债券 ETF、黄金 ETF、货币 ETF、跨境 QDII ETF 实行 T+0；股票与普通股票型 ETF 为 T+1。
T0_ETF_PREFIXES = ("511", "518", "513", "159920", "159941")


def _is_t0(tk: str) -> bool:
    return tk.split(".")[0].startswith(T0_ETF_PREFIXES)


def _limit_pct(tk: str, name: str = "") -> float:
    """返回涨跌停幅度（百分数）。a_universe.get_limit_pct 返回比例 0.10/0.20。"""
    if "ST" in str(name).upper():
        return 5.0
    try:
        v = float(au.get_limit_pct(tk))
        return v * 100.0 if v < 1.0 else v
    except Exception:
        return 20.0 if tk.startswith(("300", "301", "688")) else 10.0


def _ret_n(px: pd.DataFrame, tk: str, n: int = 20) -> Optional[float]:
    if tk not in px.columns:
        return None
    s = px[tk].dropna()
    if len(s) <= n:
        return None
    return round((float(s.iloc[-1]) / float(s.iloc[-1 - n]) - 1.0) * 100.0, 3)


def _price_matrix(price_csv: Path) -> pd.DataFrame:
    if not price_csv.exists():
        return pd.DataFrame()
    df = pd.read_csv(price_csv, usecols=["date", "ticker", "close"], dtype={"date": str, "ticker": str})
    df["ticker"] = df["ticker"].str.upper().str.strip()
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    return df.dropna().pivot_table(index="date", columns="ticker", values="close").sort_index()


def evaluate_dynamic_stops_cn(positions: List[Dict[str, Any]], params: Dict[str, Any], asof: str,
                              last_pct_chg: Dict[str, float]) -> List[Dict[str, Any]]:
    """每个持仓的 A 股动态止损。永远不会比硬底线更松。"""
    out: List[Dict[str, Any]] = []
    trig = float(params["stock_stop_tighten_trigger_pct"])
    tight = float(params["tightened_stop_pct"])
    for p in positions:
        tk = str(p.get("ticker") or "").upper()
        if not tk:
            continue
        name = str(p.get("name") or tk)
        is_etf = bool(p.get("is_etf")) or au.is_etf(tk)
        pnl = float(p.get("unrealized_pnl_pct") or 0.0)
        last = float(p.get("last_price") or 0.0)
        floor = float(HARD_SAFETY_CAGE_CN["etf_hard_stop_floor_pct"] if is_etf else HARD_SAFETY_CAGE_CN["stock_hard_stop_floor_pct"])
        lim = _limit_pct(tk, name)
        chg = last_pct_chg.get(tk)
        t1_locked = (not _is_t0(tk)) and str(p.get("entry_date") or "") >= asof  # 当日买入 → T+1 锁定（T+0 ETF 豁免）
        at_limit_down = chg is not None and chg <= -(lim - 0.2)

        if tk == au.SAFE_CASH_ETF:
            act, stop, why = "CASH_ANCHOR_EXEMPT", None, "货币 ETF 现金锚，豁免止损。"
        elif tk in DEFENSIVE_CN_ETFS:
            act, stop, why = "DEFENSIVE_ETF_BLACKSWAN_GUARD", floor, f"国债/黄金防御 ETF，仅保留 {floor:.0f}% 黑天鹅硬止损。"
        elif (not is_etf) and pnl >= trig:
            act, stop = "PARTIAL_TAKE_PROFIT_AND_TIGHTEN", max(floor, tight)
            why = f"浮盈 {pnl:+.1f}% ≥ {trig:.0f}%，兑现 {int(params['partial_profit_trim_pct'])}% 并收紧止损至 {stop:.1f}%。"
        else:
            act, stop = "ADAPTIVE_TRAILING_STOP", max(floor, -10.0 if not is_etf else -7.0)
            why = f"常规追踪止损 {stop:.1f}%（硬底线 {floor:.0f}% 不可放松）。"

        exec_note = "可于下一交易日开盘执行"
        if t1_locked:
            exec_note = "T+1 锁定：今日买入，最早下一交易日才可卖出"
        if at_limit_down:
            exec_note = f"跌停（{chg:+.2f}% / 限幅 ±{lim:.0f}%）无法成交：止损顺延至首个非跌停交易日"
        out.append({
            "ticker": tk, "name": name, "asset_type": "ETF" if is_etf else "STOCK",
            "pnl_pct": round(pnl, 2), "limit_pct": lim, "action": act,
            "dynamic_stop_pct": None if stop is None else round(stop, 2),
            "dynamic_stop_price": None if (stop is None or last <= 0) else round(last * (1.0 + stop / 100.0), 3),
            "hard_cage_floor_pct": floor, "t1_locked": t1_locked, "at_limit_down": at_limit_down,
            "execution_note_zh": exec_note, "reason_zh": why,
        })
    return out


def run_evolving_cio_cn(data_dir: Path = DATA_DIR, price_csv: Path = PRICE_CSV,
                        out_path: Optional[Path] = OUT_JSON, playbook_path: Optional[Path] = None) -> Dict[str, Any]:
    strat = _load(data_dir / "a_strategy.json")
    macro = _load(data_dir / "macro_cn.json")
    pb_kwargs = {"path": playbook_path} if playbook_path else {}
    pb = load_or_init_playbook_cn(**pb_kwargs)
    params = pb["active_params"]

    pf = strat.get("portfolio") or {}
    sig = strat.get("signals") or {}
    th = sig.get("thermometer") or {}
    positions = pf.get("positions") or []
    equity = float(pf.get("equity") or 500000.0)
    asof = str(sig.get("asof_date") or datetime.now(BJ_TZ).strftime("%Y-%m-%d"))
    base_w = {str(p["ticker"]).upper(): round(float(p.get("weight_pct") or 0) / 100.0, 4) for p in positions if p.get("ticker")}

    px = _price_matrix(price_csv)
    last_chg: Dict[str, float] = {}
    if not px.empty and len(px) >= 2:
        r = (px.iloc[-1] / px.iloc[-2] - 1.0) * 100.0
        last_chg = {k: float(v) for k, v in r.dropna().items()}

    stops = evaluate_dynamic_stops_cn(positions, params, asof, last_chg)

    # ---- 右侧主题 ETF 侦察门槛 ----
    breadth = th.get("breadth50")
    pulse = float(sig.get("policy_pulse_score") or th.get("policy_pulse_score") or 50.0)
    corr_gate = bool(th.get("corr_gate_active") or sig.get("corr_gate_active"))
    themes = [t for t in (sig.get("top_bull_themes") or []) if t.get("etf")]
    prem = {str(x.get("ticker")).upper(): float(x.get("premium_pct") or 0) for x in (strat.get("etf_premiums") or [])}
    cand = [t for t in themes if str(t["etf"]).upper() in au.ALL_ETF_CODES and prem.get(str(t["etf"]).upper(), 0.0) < 8.0][:3]
    gate_checks = {
        "breadth50": breadth, "breadth_gate": params["breadth_scout_gate"],
        "breadth_pass": breadth is not None and float(breadth) >= float(params["breadth_scout_gate"]),
        "policy_pulse": pulse, "policy_gate": params["policy_pulse_scout_gate"],
        "policy_pass": pulse >= float(params["policy_pulse_scout_gate"]),
        "no_corr_crisis": not corr_gate, "candidates": [c["etf"] for c in cand],
    }
    scout_open = gate_checks["breadth_pass"] and gate_checks["policy_pass"] and gate_checks["no_corr_crisis"] and bool(cand)

    proposed = dict(base_w)
    scouts: List[Dict[str, Any]] = []
    if scout_open:
        sleeve = float(params["right_side_scout_max_pct"])
        per = round(sleeve / len(cand), 4)
        # 从防御债券仓等比挪出侦察资金（不加杠杆）
        def_keys = [k for k in proposed if k in DEFENSIVE_CN_ETFS and k != au.SAFE_CASH_ETF]
        def_tot = sum(proposed[k] for k in def_keys)
        if def_tot > sleeve:
            for k in def_keys:
                proposed[k] = round(proposed[k] * (1.0 - sleeve / def_tot), 4)
            for c in cand:
                tk = str(c["etf"]).upper()
                proposed[tk] = round(proposed.get(tk, 0.0) + per, 4)
                scouts.append({"ticker": tk, "theme": c.get("theme"), "weight_pct": round(per * 100, 2)})

    etf_set = set(au.ALL_ETF_CODES)
    allowed = etf_set | {c for c, _, _ in au.SEED_ASHARE_STOCKS} | set(base_w)
    sector_map = {c: ind for c, _, ind in au.SEED_ASHARE_STOCKS}
    name_map = {str(p["ticker"]).upper(): str(p.get("name") or "") for p in positions}
    csi300_1d = next((x.get("change_pct") for x in (macro.get("pulse") or []) if str(x.get("ticker")).upper() == au.BENCHMARK_ETF), None)
    proposal = AIDecisionProposalCN(
        asof_date=asof, mode="right_side_scout" if scouts else "baseline_hold_with_dynamic_stops",
        target_weights=proposed, confidence=0.78 if scouts else 0.82,
        thesis="有界自我进化：主策略防守仓 + 动态止损" + ("，三重门槛通过启用主题 ETF 侦察仓" if scouts else "，侦察门槛未过维持防守"),
        invalidation="沪深300 1日跌幅 ≤ -4% 或隐含相关性危机门触发即撤销侦察仓",
        model_id="AI_CIO_DYNAMIC_CN_DETERMINISTIC",
    )
    verdict = evaluate_ai_proposal_cn(
        proposal, base_w, allowed, sector_map, etf_set, name_map=name_map,
        etf_premium_map=prem, equity_cny=equity,
        csi300_1d_pct=float(csi300_1d) if csi300_1d is not None else None,
    )

    # ---- 每日复盘进化 ----
    theme_rets = [x for x in (_ret_n(px, str(c["etf"]).upper()) for c in cand) if x is not None] if not px.empty else []
    base_ret = None
    if not px.empty and base_w:
        parts = [(w, _ret_n(px, tk)) for tk, w in base_w.items()]
        parts = [(w, r) for w, r in parts if r is not None]
        if parts:
            base_ret = round(sum(w * r for w, r in parts) / max(1e-9, sum(w for w, _ in parts)), 3)
    theme_avg = round(sum(theme_rets) / len(theme_rets), 3) if theme_rets else None
    pb, diff = reflect_and_evolve_cn(pb, asof, theme_avg, base_ret)
    if playbook_path is not None or out_path is not None:
        save_playbook_cn(pb, **pb_kwargs)

    payload = {
        "schema": "ai_cio_dynamic_cn.v1",
        "strategy_id": "AI_CIO_DYNAMIC_CN",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": asof,
        "isolated_shadow_only": True,
        "never_mutates_cn_500000_001": True,
        "baseline_strategy": (strat.get("strategy") or {}).get("id"),
        "playbook_version": pb.get("version"),
        "active_params": pb.get("active_params"),
        "hard_safety_cage": HARD_SAFETY_CAGE_CN,
        "scout_gate": gate_checks,
        "scout_open": bool(scouts),
        "right_side_scouts": scouts,
        "dynamic_stop_rules": stops,
        "baseline_weights": base_w,
        "proposed_weights": proposed,
        "risk_verdict": verdict.to_dict(),
        "reflection": {"theme_etf_ret20_pct": theme_avg, "baseline_ret20_pct": base_ret, "param_diff": diff},
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


if __name__ == "__main__":
    res = run_evolving_cio_cn()
    v = res["risk_verdict"]
    print(f"[AI_CIO_DYNAMIC_CN] asof={res['asof_date']} playbook=v{res['playbook_version']} scout_open={res['scout_open']} "
          f"verdict_passed={v['passed']} gross={v['gross_exposure_pct']}% stops={len(res['dynamic_stop_rules'])}")
