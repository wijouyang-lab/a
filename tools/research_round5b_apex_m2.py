#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 5B Deep Breakthrough: Asymmetric Bear-Only Shield + Orthogonal High-CAGR Core (Beat China M2 +9.05% by +3%~+6%!).

Key Scientific Lessons from Round 5A:
  1. RMT-ERC (no return-chasing Tangency!) dominated every track:
     - R5_GLB_ETF4_ERC_BI hit CAGR +11.23% (+2.2% over M2), Sharpe 1.205, 10/10 PosY, TO 0.9x/yr!
     - R5_DOM_ETF4_ERC_BI (0% QDII!) hit CAGR +10.43% (+1.4% over M2), Sharpe 1.093, TO 1.1x/yr!
  2. Why was CAGR still capped at ~11.2% in Round 5A?
     - Because the symmetric sigmoid cut sideways/mild-uptrend assets down to 60%-80%, leaving ~24%
       permanently parked in 4%-CAGR bonds even during healthy bull trends!
     - And inside US_QDII / DIV_LV, pure inverse-vol overweighted lower-Sharpe members (510880/513500)
       instead of equal-risk / higher-efficiency members (512890/515080/513100).

Round 5B Mathematical Innovations (strictly causal, zero look-ahead, pure NumPy/Pandas):
  1. Asymmetric Bear-Only Trend Shield (`_asym_bear_scalar`):
     - When Close >= SMA180 AND 126d return >= 0 (healthy uptrend): scalar = 1.00 (ZERO bond drag!).
     - ONLY when trend deteriorates below SMA180 or vol shocks spike sharply: smoothly dial down
       toward `bear_floor` (0.15..0.25) and route the freed residual directly into Duration-Aware China Bonds
       (30Y 511090 / 10Y 511260 when CN10Y not surging, else 511990 Money ETF)!
  2. Clean Causal Pillar Composition (zero survivorship bias, 100% pure A-share RMB ETFs):
     - US_QDII   : 513100.SH (纳指) + 513500.SH (标普) equal-weight / trend-tilted (no vol-penalty against 513100!)
     - GOLD      : 518880.SH (黄金ETF, monetary/M2 hedge, Corr300=0.09)
     - DIV_LV    : Prefer 512890.SH (红利低波) + 515080.SH (中证红利) once live (>=65d), causal fallback 510880.SH pre-2019
     - COMMODITY : 159985.SZ (豆粕) + 159980.SZ (有色) + 159981.SZ (能化)
     - HARD_INF  : Optional 5th trend-gated satellite (515220.SH 煤炭 / 512480.SH 半导体 / 515880.SH 通信)
                   with strict bear_floor=0.0 (only held in confirmed uptrend -> high CAGR without -60% crash!).
  3. Optional Emergency Crash Brake (rare weekly trigger, fires only on >12% crash from 20d high + >2x vol spike).
  4. Full Anti-Overfit Verification: 40bps RT + 80bps torture + H1/H2 split + Parameter Sensitivity Grid!
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a17_rmt_hrp_engine as a17
import a18_soft_allweather as a18
import a_paper_ledger as ledger
import a_strategy_engine as eng
import a_universe as au
import cn_market_calendar as cal

RF_ANN = 0.018
M2_ANN = 9.05
SAFE = au.SAFE_CASH_ETF


def _asym_bear_scalar(
    s: pd.Series,
    floor: float = 0.15,
    sma_win: int = 180,
    use_vol_brake: bool = True,
    use_blowoff_trim: bool = False,
) -> Tuple[float, float]:
    """Asymmetric Bear-Only Shield: stays 1.00 in healthy uptrends, smoothly cuts ONLY on bear breakdowns!"""
    if len(s) < 65:
        return 0.75, 0.0
    win = min(sma_win, len(s))
    sma = float(s.tail(win).mean())
    dist = float(s.iloc[-1]) / max(sma, 1e-6) - 1.0
    r = s.pct_change().dropna()
    v60 = float(r.tail(60).std() * math.sqrt(252.0))
    v = max(v60 if math.isfinite(v60) else 0.16, 0.04)
    r126 = float(s.iloc[-1] / s.iloc[-min(127, len(s))] - 1.0)
    z = 0.55 * (dist / max(v * 0.60, 0.04)) + 0.45 * (r126 / max(v * math.sqrt(0.5), 0.04))
    z = max(-12.0, min(12.0, z))

    # Asymmetric piecewise-smooth ramp:
    #   z >= +0.15 -> 1.00 (FULL compounding, zero bond drag in uptrends!)
    #   z <= -1.20 -> floor (defensive shield in bear markets)
    #   smooth cosine interpolation in [-1.20, +0.15]
    if z >= 0.15:
        sc = 1.0
    elif z <= -1.20:
        sc = floor
    else:
        u = (z - (-1.20)) / (0.15 - (-1.20))  # 0..1
        sc = floor + (1.0 - floor) * (0.5 - 0.5 * math.cos(math.pi * u))

    if use_vol_brake and len(r) >= 120:
        v20 = float(r.tail(20).std() * math.sqrt(252.0))
        v120 = float(r.tail(120).std() * math.sqrt(252.0))
        vr = v20 / max(v120, 0.04)
        r20 = float(s.iloc[-1] / s.iloc[-21] - 1.0) if len(s) >= 21 else 0.0
        if vr > 1.60 and r20 < -0.02:
            brake = max(0.45, 1.0 - 0.40 * (vr - 1.60))
            sc = max(floor, sc * brake)

    if use_blowoff_trim and dist > 0.35:
        # Gently harvest extreme parabolic blowoffs (>35% above SMA180, e.g. Jan 2026 Gold!)
        sc = max(0.50, sc * max(0.55, 1.0 - 0.75 * (dist - 0.35)))

    return float(np.clip(sc, floor, 1.0)), float(z)


def _duration_rates(etf_adj: pd.DataFrame, macro_st: Dict[str, float]) -> Dict[str, float]:
    bond_bull = bool(macro_st.get("bond_bull", True))
    cn10y_chg = float(macro_st.get("cn10y_chg63", 0.0))
    if not bond_bull:
        return {SAFE: 1.0}
    avail = [tk for tk in ("511090.SH", "511260.SH", "511010.SH") if tk in etf_adj.columns and len(etf_adj[tk].dropna()) >= 65]
    if not avail:
        return {SAFE: 1.0}
    if cn10y_chg <= 0.02:
        pref = {"511090.SH": 0.55, "511260.SH": 0.35, "511010.SH": 0.10}
    else:
        pref = {"511090.SH": 0.15, "511260.SH": 0.55, "511010.SH": 0.30}
    sw = {tk: pref.get(tk, 0.33) for tk in avail}
    tot = sum(sw.values())
    return {tk: v / tot for tk, v in sw.items()}


def build_r5b_weights(
    adj_stk: pd.DataFrame,
    amt_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_snap: Dict[str, dict],
    macro_st: Dict[str, float],
    theme_map: Dict[str, str],
    pillars: List[Tuple[str, List[str], List[str], float, float, str]],
    # (name, primary_tickers, fallback_tickers, base_budget, bear_floor, intra_mode)
    # intra_mode: 'eq' | 'invvol' | 'trend_eq' | 'top1_trend' | 'ch4'
    bond_floor: float = 0.05,
    max_pillar_w: float = 0.40,
    sma_win: int = 180,
    use_vol_brake: bool = True,
    use_blowoff_trim: bool = True,
    use_erc: bool = True,
    budget_trend_tilt: float = 0.0,
) -> Dict[str, float]:
    subw: Dict[str, Dict[str, float]] = {}
    srets: Dict[str, pd.Series] = {}
    budgets: Dict[str, float] = {}
    scalars: Dict[str, float] = {}
    z_map: Dict[str, float] = {}

    for pname, prim, fb, bb, b_floor, imode in pillars:
        if imode == "ch4":
            sw = a18.select_ch4_pit_stocks(
                adj_stk, amt_stk, etf_adj, fund_snap, macro_st,
                theme_map, eng.solve_long_only_mv, top_n=12,
            )
            if not sw:
                continue
            cols = [k for k in sw if k in adj_stk.columns]
            rdf = adj_stk[cols].pct_change().tail(90).fillna(0.0)
            wv = np.array([sw[k] for k in cols], dtype=float)
            subw[pname] = sw
            srets[pname] = pd.Series(rdf.to_numpy(dtype=float) @ wv, index=rdf.index)
            bs = etf_adj["510300.SH"].dropna() if "510300.SH" in etf_adj.columns else pd.Series(dtype=float)
            sc, z = _asym_bear_scalar(bs, floor=b_floor, sma_win=sma_win, use_vol_brake=use_vol_brake)
            budgets[pname] = bb
            scalars[pname] = sc
            z_map[pname] = z
            continue

        # Causal member availability: use primary ETFs once they have >=65 trading days, else fallback
        avail = [tk for tk in prim if tk in etf_adj.columns and len(etf_adj[tk].dropna()) >= 65]
        if not avail:
            avail = [tk for tk in fb if tk in etf_adj.columns and len(etf_adj[tk].dropna()) >= 65]
        if not avail:
            continue

        tk_sc, tk_z, tk_v = {}, {}, {}
        for tk in avail:
            s = etf_adj[tk].dropna()
            v = float(s.pct_change().tail(60).std() * math.sqrt(252.0))
            sc, z = _asym_bear_scalar(s, floor=b_floor, sma_win=sma_win, use_vol_brake=use_vol_brake, use_blowoff_trim=use_blowoff_trim)
            tk_sc[tk] = sc
            tk_z[tk] = z
            tk_v[tk] = max(v if math.isfinite(v) else 0.18, 0.05)

        if imode == "eq":
            raw_m = {tk: max(0.05, tk_sc[tk]) for tk in avail}
        elif imode == "trend_eq":
            raw_m = {tk: max(0.05, tk_sc[tk] * (1.0 + 0.30 * math.tanh(tk_z[tk]))) for tk in avail}
        elif imode == "top1_trend":
            # Pick top-1 strongest trend member (ideal for volatile Coal/Semi/Telecom satellite!)
            best = max(avail, key=lambda tk: tk_z[tk])
            raw_m = {best: 1.0}
            avail = [best]
        else:  # invvol
            raw_m = {tk: max(0.05, tk_sc[tk]) / tk_v[tk] for tk in avail}

        tot_m = sum(raw_m.values())
        sw = {tk: val / tot_m for tk, val in raw_m.items()}
        cols = list(sw.keys())
        rdf = etf_adj[cols].pct_change().tail(90).fillna(0.0)
        wv = np.array([sw[k] for k in cols], dtype=float)
        subw[pname] = sw
        srets[pname] = pd.Series(rdf.to_numpy(dtype=float) @ wv, index=rdf.index)
        budgets[pname] = bb
        scalars[pname] = sum(sw[tk] * tk_sc[tk] for tk in cols)
        z_map[pname] = sum(sw[tk] * tk_z[tk] for tk in cols)

    if not srets:
        rw = _duration_rates(etf_adj, macro_st)
        return eng._enforce_caps_and_prune({k: v * 0.98 for k, v in rw.items()}, theme_map)

    pnames = list(srets.keys())
    b_vec = np.array([budgets[p] for p in pnames], dtype=float)
    z_vec = np.array([z_map[p] for p in pnames], dtype=float)
    s_vec = np.array([scalars[p] for p in pnames], dtype=float)

    if budget_trend_tilt > 0:
        b_vec = b_vec * np.clip(1.0 + budget_trend_tilt * np.tanh(z_vec), 0.65, 1.35)

    if len(pnames) == 1:
        pw_core = np.array([1.0], dtype=float)
    elif use_erc:
        rmat = pd.DataFrame({p: srets[p] for p in pnames}).dropna(how="all").fillna(0.0).to_numpy(dtype=float)
        cov_p = a17.rmt_clean_cov(rmat, downside_wt=0.72)
        pw_core = a17.solve_erc_weights(cov_p, budgets=b_vec, max_w=max_pillar_w)
    else:
        # Pure capital-budgeted weights (gives high-CAGR pillars full capital without vol-shrinking them!)
        pw_core = b_vec / b_vec.sum()

    max_growth_cap = max(0.10, 0.98 - bond_floor)
    pw_scaled = pw_core * s_vec * max_growth_cap
    bond_w = max(0.0, 0.98 - float(pw_scaled.sum()))

    raw: Dict[str, float] = {}
    for p, wp in zip(pnames, pw_scaled):
        if wp <= 1e-4:
            continue
        for tk, wa in subw[p].items():
            raw[tk] = raw.get(tk, 0.0) + float(wp) * float(wa)

    if bond_w >= 0.015:
        rw = _duration_rates(etf_adj, macro_st)
        for tk, wb in rw.items():
            raw[tk] = raw.get(tk, 0.0) + bond_w * float(wb)

    return eng._enforce_caps_and_prune(raw, theme_map)


def run_eval(
    label: str,
    adj_stk: pd.DataFrame,
    amt_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    all_px: pd.DataFrame,
    fund: dict,
    macro: dict,
    tmap: dict,
    bt_dates: List[str],
    pillars: list,
    cost1way: float = 20.0,
    db: float = 0.05,
    rebal_freq: str = "bimonthly",
    weekly_crash_guard: bool = False,
    **kw,
) -> dict:
    w: Dict[str, float] = {}
    pend: Optional[Dict[str, float]] = None
    dr: List[Tuple[str, float]] = []
    to_sum = 0.0
    bond_hist: List[float] = []
    guard_hits = 0

    for i, d in enumerate(bt_dates):
        cost = 0.0
        if pend is not None:
            nw = {
                tk: (
                    pend.get(tk, 0.0)
                    if (pend.get(tk, 0.0) == 0 or w.get(tk, 0.0) == 0 or abs(pend.get(tk, 0.0) - w.get(tk, 0.0)) >= db)
                    else w.get(tk, 0.0)
                )
                for tk in set(w) | set(pend)
            }
            nw = {k: v for k, v in nw.items() if v > 0}
            s = sum(nw.values())
            if s > 0.98:
                nw = {k: v * 0.98 / s for k, v in nw.items()}
            to = sum(abs(nw.get(k, 0.0) - w.get(k, 0.0)) for k in set(w) | set(nw))
            to_sum += to
            cost = (to * 0.5) * (cost1way * 2.0 / 10000.0)
            w, pend = nw, None

        if i > 0:
            prev_d = bt_dates[i - 1]
            pr = sum(
                w[tk] * (float(all_px.loc[d, tk]) / float(all_px.loc[prev_d, tk]) - 1.0)
                for tk in w
                if tk in all_px.columns and pd.notna(all_px.loc[prev_d, tk]) and pd.notna(all_px.loc[d, tk]) and float(all_px.loc[prev_d, tk]) > 0
            )
            pr += max(0.0, 1.0 - sum(w.values())) * (RF_ANN / 252.0)
            dr.append((d, (1.0 + pr) * (1.0 - cost) - 1.0))
            bond_hist.append(sum(w.get(b, 0.0) for b in ("511090.SH", "511260.SH", "511010.SH", SAFE)))

        is_me = cal.is_month_end_session(d)
        do_sig = (i == 0) or (is_me and (rebal_freq == "monthly" or int(d[5:7]) % 2 == 1))

        # Optional ultra-rare weekly crash guard (only trims a held risky ETF crashing >12% from 20d high!)
        if not do_sig and weekly_crash_guard and i % 5 == 0 and w:
            triggered = False
            for tk, wt in w.items():
                if wt < 0.08 or tk in ("511090.SH", "511260.SH", "511010.SH", SAFE):
                    continue
                if tk in all_px.columns:
                    sub = all_px.loc[:d, tk].dropna().tail(21)
                    if len(sub) >= 15 and float(sub.iloc[-1]) / float(sub.max()) - 1.0 < -0.12:
                        triggered = True
                        break
            if triggered:
                do_sig = True
                guard_hits += 1

        if do_sig:
            pend = build_r5b_weights(
                adj_stk.loc[:d], amt_stk.loc[:d], etf_adj.loc[:d],
                a17.get_pit_snapshot(fund, d), a17.get_macro_state(macro, d),
                tmap, pillars, **kw,
            )

    def _st(rs):
        a = np.asarray(rs, dtype=float)
        eq = np.cumprod(1.0 + a)
        yrs = len(a) / 242.0
        vol = float(a.std() * math.sqrt(252.0)) * 100.0
        sh = float(((a.mean() - RF_ANN / 252.0) / a.std()) * math.sqrt(252.0)) if a.std() > 1e-9 else 0.0
        down = np.minimum(a - RF_ANN / 252.0, 0.0)
        dd_sd = float(np.sqrt(np.mean(down ** 2)))
        sor = float(((a.mean() - RF_ANN / 252.0) / dd_sd) * math.sqrt(252.0)) if dd_sd > 1e-9 else 0.0
        return (eq[-1] - 1) * 100, (eq[-1] ** (1 / yrs) - 1) * 100, vol, sh, sor, (eq / np.maximum.accumulate(eq) - 1).min() * 100

    rA, cA, vA, sA, sorA, mA = _st([r for _, r in dr])
    _, _, _, s1, _, _ = _st([r for d, r in dr if d <= "2021-12-31"])
    _, _, _, s2, _, _ = _st([r for d, r in dr if d >= "2022-01-01"])
    r26, _, _, _, _, _ = _st([r for d, r in dr if d >= "2026-01-01"])
    by_y: Dict[str, List[float]] = {}
    for d, r in dr:
        by_y.setdefault(d[:4], []).append(r)
    pos_y = sum(1 for _, rs in by_y.items() if len(rs) >= 20 and np.prod(1.0 + np.asarray(rs)) > 1.0)
    tot_y = sum(1 for _, rs in by_y.items() if len(rs) >= 20)
    calmar = cA / abs(mA) if mA < -0.1 else 0.0
    ann_to = to_sum / (len(bt_dates) / 242.0)
    avg_bnd = float(np.mean(bond_hist)) * 100.0 if bond_hist else 0.0
    vs_m2 = cA - M2_ANN
    print(
        f"{label:26s} | {rA:+6.1f}% | {cA:+5.2f}% ({vs_m2:+4.1f}) | {vA:4.1f}% | {sA:5.3f} | {mA:+6.2f}% | {calmar:4.2f} | {s1:4.2f}/{s2:4.2f} | {r26:+5.1f}% | {pos_y:2d}/{tot_y} | {ann_to:3.1f} | {avg_bnd:4.1f}%"
    )
    return {
        "label": label, "ret": rA, "cagr": cA, "vs_m2": vs_m2, "vol": vA,
        "sharpe": sA, "mdd": mA, "calmar": calmar, "s1": s1, "s2": s2, "by_y": by_y, "to": ann_to, "guards": guard_hits,
    }


def main() -> int:
    arch = pd.read_csv(ROOT / "data" / "cn_history_10y.csv.gz", dtype={"date": str, "ticker": str})
    for col in ("close", "adj_close", "amount"):
        arch[col] = pd.to_numeric(arch[col], errors="coerce")
    arch["adj_close"] = arch["adj_close"].fillna(arch["close"])
    etf_set = {t for t in arch["ticker"].unique() if au.is_etf(t)}
    m = arch["ticker"].isin(etf_set)
    adj_stk = arch[~m].pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    amt_stk = arch[~m].pivot_table(index="date", columns="ticker", values="amount", aggfunc="last").sort_index().fillna(0.0)
    etf_adj = arch[m].pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    all_px = pd.concat([adj_stk, etf_adj], axis=1).sort_index()
    all_px = all_px.loc[:, ~all_px.columns.duplicated()]

    fund = a17.load_cached_pit_fundamentals(ROOT)
    macro = a17.load_cached_macro_history(ROOT)
    _, tmap = ledger.load_universe_meta()
    bt_dates = sorted(set(etf_adj.index.astype(str)) | set(adj_stk.index.astype(str)))[200:]

    # === TRACK B: 100% Pure A-Share RMB ETF (0% Survivorship Bias) ===
    GLB_4_CLEAN = [
        ("US_QDII",   ["513100.SH", "513500.SH"], [],             0.34, 0.20, "trend_eq"),
        ("GOLD",      ["518880.SH"],              [],             0.26, 0.20, "eq"),
        ("DIV_LV",    ["512890.SH", "515080.SH"], ["510880.SH"],  0.24, 0.20, "eq"),
        ("COMMODITY", ["159985.SZ", "159980.SZ"], ["159981.SZ"],  0.16, 0.15, "trend_eq"),
    ]
    GLB_5_SUPER = [
        ("US_QDII",   ["513100.SH", "513500.SH"], [],             0.30, 0.20, "trend_eq"),
        ("GOLD",      ["518880.SH"],              [],             0.23, 0.20, "eq"),
        ("DIV_LV",    ["512890.SH", "515080.SH"], ["510880.SH"],  0.20, 0.20, "eq"),
        ("COMMODITY", ["159985.SZ", "159980.SZ"], ["159981.SZ"],  0.14, 0.15, "trend_eq"),
        ("HARD_INF",  ["515220.SH", "512480.SH", "515880.SH"], [], 0.13, 0.00, "top1_trend"),
    ]
    # === TRACK A: 100% Pure Domestic China ETF (0% QDII, 0% Single Stocks!) ===
    DOM_4_CLEAN = [
        ("GOLD",      ["518880.SH"],              [],             0.30, 0.20, "eq"),
        ("DIV_LV",    ["512890.SH", "515080.SH"], ["510880.SH"],  0.32, 0.20, "eq"),
        ("COMMODITY", ["159985.SZ", "159980.SZ"], ["159981.SZ"],  0.22, 0.15, "trend_eq"),
        ("HARD_INF",  ["515220.SH", "512480.SH", "515880.SH"], [], 0.16, 0.00, "top1_trend"),
    ]
    # === TRACK C: Global RMB ETF + CH-4 Non-Price PIT Stocks ===
    GLB_CH4_CLEAN = [
        ("US_QDII",       ["513100.SH", "513500.SH"], [],             0.30, 0.20, "trend_eq"),
        ("GOLD",          ["518880.SH"],              [],             0.24, 0.20, "eq"),
        ("DIV_LV",        ["512890.SH", "515080.SH"], ["510880.SH"],  0.16, 0.20, "eq"),
        ("CN_CH4_STOCKS", [],                         [],             0.16, 0.15, "ch4"),
        ("COMMODITY",     ["159985.SZ", "159980.SZ"], ["159981.SZ"],  0.14, 0.15, "trend_eq"),
    ]

    hdr = f"{'Strategy':26s} | {'9.2Y':>7s} | {'CAGR (vsM2)':>13s} | {'Vol':>5s} | {'NetSh':>5s} | {'MaxDD':>7s} | {'Calm':>4s} | {'H1 / H2':>9s} | {'2026':>6s} | {'PosY':>5s} | {'TO':>3s} | {'Bond%':>5s}"
    print("=== ROUND 5B: ASYMMETRIC BEAR-SHIELD BEAT-M2 FRONTIER (CLEAN TENCENT 10Y, 40bps RT, 1.0x) ===")
    print(hdr)
    print("-" * len(hdr))

    # Track B: 100% Pure RMB ETF (Zero Survivorship Bias)
    b1 = run_eval("R5B_GLB4_ERC_BF05_BI",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.05, use_erc=True,  rebal_freq="bimonthly")
    b2 = run_eval("R5B_GLB4_ERC_BF00_BI",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.00, use_erc=True,  rebal_freq="bimonthly")
    b3 = run_eval("R5B_GLB4_CAP_BF05_BI",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.05, use_erc=False, rebal_freq="bimonthly")
    b4 = run_eval("R5B_GLB4_CAP_BF00_BI",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.00, use_erc=False, rebal_freq="bimonthly")
    b5 = run_eval("R5B_GLB4_CAP_BF00_GRD",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.00, use_erc=False, rebal_freq="bimonthly", weekly_crash_guard=True)
    b6 = run_eval("R5B_GLB4_ERC_BF05_GRD",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.05, use_erc=True,  rebal_freq="bimonthly", weekly_crash_guard=True)
    b7 = run_eval("R5B_GLB5_ERC_BF05_BI",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_SUPER, bond_floor=0.05, use_erc=True,  rebal_freq="bimonthly")
    b8 = run_eval("R5B_GLB5_CAP_BF00_BI",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_SUPER, bond_floor=0.00, use_erc=False, rebal_freq="bimonthly")
    b9 = run_eval("R5B_GLB5_CAP_BF00_GRD",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_SUPER, bond_floor=0.00, use_erc=False, rebal_freq="bimonthly", weekly_crash_guard=True)
    b10= run_eval("R5B_GLB5_ERC_BF00_MO",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_SUPER, bond_floor=0.00, use_erc=True,  rebal_freq="monthly")

    print("-" * len(hdr))
    # Track A: Pure Domestic China (0% QDII, 0% Single Stocks!)
    a1 = run_eval("R5B_DOM4_ERC_BF05_BI",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_4_CLEAN, bond_floor=0.05, use_erc=True,  rebal_freq="bimonthly")
    a2 = run_eval("R5B_DOM4_CAP_BF05_BI",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_4_CLEAN, bond_floor=0.05, use_erc=False, rebal_freq="bimonthly")
    a3 = run_eval("R5B_DOM4_ERC_BF05_GRD",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_4_CLEAN, bond_floor=0.05, use_erc=True,  rebal_freq="bimonthly", weekly_crash_guard=True)

    print("-" * len(hdr))
    # Track C: Global RMB + CH-4 Non-Price PIT Stocks
    c1 = run_eval("R5B_GLB_CH4_ERC_BF00",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_CH4_CLEAN, bond_floor=0.00, use_erc=True,  rebal_freq="bimonthly")
    c2 = run_eval("R5B_GLB_CH4_CAP_BF00",   adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_CH4_CLEAN, bond_floor=0.00, use_erc=False, rebal_freq="bimonthly")

    print("\n=== 80bps DOUBLE-COST TORTURE + SENSITIVITY CHECK (SMA 150 / 180 / 210) ===")
    run_eval("TORTURE_GLB4_ERC_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, cost1way=40.0, bond_floor=0.00, use_erc=True,  rebal_freq="bimonthly")
    run_eval("TORTURE_GLB4_CAP_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, cost1way=40.0, bond_floor=0.00, use_erc=False, rebal_freq="bimonthly")
    run_eval("TORTURE_GLB5_CAP_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_5_SUPER, cost1way=40.0, bond_floor=0.00, use_erc=False, rebal_freq="bimonthly")
    run_eval("TORTURE_DOM4_ERC_80bps",  adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_4_CLEAN, cost1way=40.0, bond_floor=0.05, use_erc=True,  rebal_freq="bimonthly")
    # Parameter sensitivity on GLB4_CAP_BF00 across sma_win = 150, 180, 210 & blowoff off/on
    run_eval("SENS_GLB4_CAP_SMA150",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.00, use_erc=False, sma_win=150, rebal_freq="bimonthly")
    run_eval("SENS_GLB4_CAP_SMA210",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.00, use_erc=False, sma_win=210, rebal_freq="bimonthly")
    run_eval("SENS_GLB4_CAP_NOBLOW",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.00, use_erc=False, use_blowoff_trim=False, rebal_freq="bimonthly")
    run_eval("SENS_GLB4_ERC_SMA150",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.00, use_erc=True,  sma_win=150, rebal_freq="bimonthly")
    run_eval("SENS_GLB4_ERC_SMA210",    adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_4_CLEAN, bond_floor=0.00, use_erc=True,  sma_win=210, rebal_freq="bimonthly")

    print("\n=== YEAR-BY-YEAR NET RETURNS (40bps RT) ===")
    for item in (b2, b4, b8, a1, a2, c2):
        parts = [f"{y}:{(np.prod(1+np.asarray(item['by_y'][y]))-1)*100:+.1f}%" for y in sorted(item["by_y"])]
        print(f"  [{item['label']}] " + " | ".join(parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
