#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 4B Deep Alpha Research: CH-4 Academic China Factors + Duration-Aware Rates + Anti-Fan Frontier.

Lessons learned from Round 4A (disproved dead end):
  - Chasing 15 thematic A-share sector ETFs at month-end ("electric fan rotation") doubled turnover
    (3.0x -> 6.4x) and cut Net Sharpe from 1.36 -> 0.97. NEVER chase noisy A-share sector ETFs!

Round 4B Hypotheses (grounded in Liu-Stambaugh-Yuan JFE 2019 CH-4 + Two-Fund Separation):
  1. CH-4 China Non-Price + Microstructure Stock Alpha (`select_ch4_pit_stocks`):
       - Valuation & Cash Yield: PIT EP (Earnings/Price) + OCF/Price + Dividend Yield
       - Retail Crowding Penalty (Liu-Stambaugh-Yuan PMO/Turnover): -log(Amt20 / Amt120)
         (penalizes retail FOMO volume spikes that systematically crash next month in A-shares!)
       - Quality & Accrual Integrity: ROE + OCF/EPS cash conversion
       - Anti-Blowoff Low-Idio-Vol + Pullback-in-Uptrend (-r20 inside Close > SMA120)
  2. Duration-Aware China Sovereign Rates Sleeve:
       - When CN10Y yield is falling (cn10y_chg63 <= 0): weight 30Y (511090) & 10Y (511260) bonds higher
         (captures 2x-3x the CAGR of 5Y bonds at the same ~1.5 Sharpe with negative equity crash beta!).
       - When CN10Y rises modestly (0 < chg <= +25bps): prefer 5Y/10Y defensive carry.
       - When CN10Y surges (> +25bps): route to 511990 Money ETF.
  3. Zero-Fan High-Efficiency Orthogonal Frontier (low turnover 1.8x-3.0x/yr!):
       - Combines ONLY genuine high-Sharpe orthogonal engines (Rates-Duration, Gold, Dividend+Convertible,
         CH-4 PIT A-Shares, Commodities, and [Track B] Core Global QDII).
       - Explores exact Pareto curve across risk-budget aggressiveness (Conservative -> Balanced -> High-CAGR)
         at strict 1.0x zero leverage and exact 40bps RT & 80bps torture net-of-cost accounting!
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
import a_paper_ledger as ledger
import a_strategy_engine as eng
import a_universe as au
import cn_market_calendar as cal

RF_ANN = 0.018
SAFE = au.SAFE_CASH_ETF
ALL_EXTRA_ETFS = {
    "513500.SH", "513030.SH", "513520.SH", "510900.SH", "511380.SH",
    "512100.SH", "159949.SZ", "515080.SH", "513050.SH", "159920.SZ", "512000.SH",
}


def select_ch4_pit_stocks(
    adj_stk: pd.DataFrame,
    amt_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_snap: Dict[str, dict],
    macro_st: Dict[str, float],
    theme_map: Dict[str, str],
    top_n: int = 12,
) -> Dict[str, float]:
    """CH-4 China Academic Alpha: PIT EP/OCF/Div/ROE + Low Abnormal Turnover + Pullback-in-Uptrend + Low-IVOL."""
    if adj_stk.empty or len(adj_stk) < 125:
        return {}
    rets = adj_stk.pct_change()
    b_ret = etf_adj["510300.SH"].pct_change().reindex(rets.index).fillna(0.0) if "510300.SH" in etf_adj.columns else pd.Series(0.0, index=rets.index)

    pmi = float(macro_st.get("pmi_mfg", 50.0))
    m1m2 = float(macro_st.get("m1_m2_chg3", 0.0))
    grw_w = float(np.clip(0.32 + 0.18 * math.tanh((pmi - 50.2) / 1.5) + 0.12 * math.tanh(m1m2 / 2.5), 0.15, 0.58))
    val_w = 1.0 - grw_w

    rows = []
    for tk in adj_stk.columns:
        s = adj_stk[tk].dropna()
        if len(s) < 125:
            continue
        last_px = float(s.iloc[-1])
        if last_px <= 2.5:
            continue
        r20 = float(s.iloc[-1] / s.iloc[-21] - 1.0)
        if r20 > 0.35:
            continue
        sma120 = float(s.tail(120).mean())
        if last_px < sma120 * 0.93:
            continue

        r_tk = rets[tk].tail(60).dropna()
        if len(r_tk) < 40:
            continue
        vol60 = float(r_tk.std() * math.sqrt(252.0))
        if not math.isfinite(vol60) or vol60 < 0.05:
            continue
        ab = b_ret.reindex(r_tk.index).fillna(0.0)
        bv = float(ab.var())
        beta = float(np.cov(r_tk, ab)[0, 1] / bv) if bv > 1e-10 else 1.0
        idio = float((r_tk - beta * ab).std() * math.sqrt(252.0))

        # Liu-Stambaugh-Yuan Abnormal Turnover Factor: -log(Amt20 / Amt120)
        # Penalizes overheated retail crowding spikes!
        abn_turn = 0.0
        if tk in amt_stk.columns:
            am = amt_stk[tk].dropna()
            if len(am) >= 120:
                a20 = float(am.tail(20).mean())
                a120 = float(am.tail(120).mean())
                if a20 > 0 and a120 > 0:
                    abn_turn = -math.log(a20 / a120)

        # Pullback-in-uptrend (short-term 20d reversal inside 126d positive trend)
        r126 = float(s.iloc[-6] / s.iloc[-127] - 1.0) if len(s) >= 127 else 0.0
        rev20 = -r20 if r126 > -0.05 else 0.0
        mom126 = r126 / max(vol60, 0.12)

        fs = fund_snap.get(tk) or {}
        eps = fs.get("eps_ann", np.nan)
        cf_q = fs.get("cf_qual", np.nan)
        ep = (eps / last_px) if (math.isfinite(eps) and last_px > 0) else np.nan
        ocf_y = (cf_q * eps / last_px) if (math.isfinite(cf_q) and math.isfinite(eps) and eps > 0 and last_px > 0) else np.nan

        rows.append({
            "ticker": tk, "theme": theme_map.get(tk, "其他行业"),
            "roe": fs.get("roe_ann", np.nan), "cf_q": cf_q,
            "np_yoy": fs.get("np_yoy", np.nan), "np_qoq": fs.get("np_qoq", np.nan),
            "ep": ep, "ocf_y": ocf_y, "div_y": fs.get("div_yield", np.nan),
            "abn_turn": abn_turn, "rev20": rev20, "mom126": mom126, "neg_idio": -idio,
        })
    if len(rows) < 5:
        return {}
    df = pd.DataFrame(rows)

    def _z(col: pd.Series) -> pd.Series:
        valid = col.dropna()
        if len(valid) < 5 or float(valid.std()) < 1e-9:
            return pd.Series(0.0, index=col.index)
        filled = col.fillna(float(valid.median()))
        return ((filled - float(filled.mean())) / max(float(filled.std()), 1e-9)).clip(-3.0, 3.0)

    # CH-4 China Value + CashFlow + Low-Crowding + Low-Vol + Pullback Pillar
    p_ch4 = (
        0.24 * _z(df["div_y"].clip(0, 12))
        + 0.22 * _z(df["ocf_y"].clip(-0.1, 0.35))
        + 0.16 * _z(df["ep"].clip(-0.1, 0.25))
        + 0.16 * _z(df["abn_turn"].clip(-1.5, 1.5))
        + 0.14 * _z(df["neg_idio"])
        + 0.08 * _z(df["rev20"].clip(-0.25, 0.25))
    )
    # Quality + SUE Growth + Trend Pillar
    p_qgrw = (
        0.30 * _z(df["roe"].clip(-20, 60))
        + 0.20 * _z(df["cf_q"])
        + 0.20 * _z(df["np_yoy"].clip(-60, 150))
        + 0.12 * _z(df["np_qoq"].clip(-60, 150))
        + 0.18 * _z(df["mom126"])
    )
    df["score"] = val_w * p_ch4 + grw_w * p_qgrw
    df = df.sort_values("score", ascending=False).reset_index(drop=True)

    picked, sec_cnt = [], {}
    for _, r in df.iterrows():
        sec = str(r["theme"])
        if sec_cnt.get(sec, 0) >= 3:
            continue
        picked.append(str(r["ticker"]))
        sec_cnt[sec] = sec_cnt.get(sec, 0) + 1
        if len(picked) >= top_n:
            break
    if len(picked) < 2:
        return {}
    sub_r = adj_stk[picked].pct_change().tail(90).fillna(0.0).to_numpy(dtype=float)
    cov = a17.rmt_clean_cov(sub_r, downside_wt=0.75)
    mu_map = dict(zip(df["ticker"], df["score"]))
    mu = np.array([max(0.0, float(mu_map.get(tk, 0.0))) * 0.03 for tk in picked], dtype=float)
    w = eng.solve_long_only_mv(cov, mu=mu, gamma=4.2, max_w=min(0.15, 1.5 / len(picked)))
    return {tk: float(wt) for tk, wt in zip(picked, w) if wt > 0.01}


def build_duration_rates_sleeve(etf_adj: pd.DataFrame, macro_st: Dict[str, float]) -> Dict[str, float]:
    """Duration-aware China Sovereign Rates sleeve (extends into 10Y/30Y when CN10Y yield falls!)."""
    bond_bull = bool(macro_st.get("bond_bull", True))
    cn10y_chg = float(macro_st.get("cn10y_chg63", 0.0))
    if not bond_bull:
        return {SAFE: 1.0}
    avail = {}
    for tk in ("511090.SH", "511260.SH", "511010.SH"):
        if tk in etf_adj.columns:
            s = etf_adj[tk].dropna()
            if len(s) >= 65 and a17.multi_horizon_tsmom_signal(s) > -0.15:
                avail[tk] = s
    if not avail:
        return {SAFE: 1.0}
    # When yields are falling (cn10y_chg <= 0): favor longer duration (30Y > 10Y > 5Y) for higher CAGR at same Sharpe!
    if cn10y_chg <= 0.0:
        pref = {"511090.SH": 0.45, "511260.SH": 0.40, "511010.SH": 0.15}
    else:
        pref = {"511090.SH": 0.15, "511260.SH": 0.45, "511010.SH": 0.40}
    w = {tk: pref[tk] for tk in avail}
    tot = sum(w.values())
    return {tk: v / tot for tk, v in w.items()}


def build_r4b_weights(
    adj_stk: pd.DataFrame,
    amt_stk: pd.DataFrame,
    etf_adj: pd.DataFrame,
    fund_snap: Dict[str, dict],
    macro_st: Dict[str, float],
    theme_map: Dict[str, str],
    bucket_specs: List[Tuple[str, List[str], float]],
    hrp_blend: float = 0.65,
    max_bucket_w: float = 0.50,
    rate_floor: float = 0.20,
    use_duration_rates: bool = True,
    use_ch4: bool = True,
    gold_boost: float = 1.0,
) -> Dict[str, float]:
    bond_bull = bool(macro_st.get("bond_bull", True))
    cn10y_chg = float(macro_st.get("cn10y_chg63", 0.0))

    subw: Dict[str, Dict[str, float]] = {}
    srets: Dict[str, pd.Series] = {}
    budgets: Dict[str, float] = {}

    for bname, members, base_b in bucket_specs:
        if bname == "RATES" and use_duration_rates:
            if not bond_bull:
                continue
            sw = build_duration_rates_sleeve(etf_adj, macro_st)
            if list(sw.keys()) == [SAFE]:
                continue
            cols = [k for k in sw if k in etf_adj.columns]
            rdf = etf_adj[cols].pct_change().tail(90).fillna(0.0)
            wv = np.array([sw[k] for k in cols], dtype=float)
            subw[bname] = sw
            srets[bname] = pd.Series(rdf.to_numpy(dtype=float) @ wv, index=rdf.index)
            tilt = 1.15 if cn10y_chg < -0.05 else 0.90
            budgets[bname] = base_b * tilt
            continue

        if bname == "CN_CH4_STOCKS":
            bs = etf_adj["510300.SH"].dropna() if "510300.SH" in etf_adj.columns else pd.Series(dtype=float)
            bt = a17.multi_horizon_tsmom_signal(bs) if len(bs) >= 65 else 0.0
            if bt < -0.25 and macro_st["macro_equity_score"] < 0.45:
                continue
            if use_ch4:
                sw = select_ch4_pit_stocks(adj_stk, amt_stk, etf_adj, fund_snap, macro_st, theme_map, top_n=12)
            else:
                sw = a17._select_pit_stocks(adj_stk, etf_adj, fund_snap, macro_st, theme_map, eng.solve_long_only_mv, {}, top_n=12)
            if not sw:
                continue
            cols = [k for k in sw if k in adj_stk.columns]
            rdf = adj_stk[cols].pct_change().tail(90).fillna(0.0)
            wv = np.array([sw[k] for k in cols], dtype=float)
            subw[bname] = sw
            srets[bname] = pd.Series(rdf.to_numpy(dtype=float) @ wv, index=rdf.index)
            tilt = float(np.clip(0.55 + 0.45 * bt + 0.30 * (macro_st["macro_equity_score"] - 0.5), 0.25, 1.35))
            budgets[bname] = base_b * tilt
            continue

        cands = []
        for tk in members:
            if tk not in etf_adj.columns:
                continue
            if bname == "RATES" and not bond_bull:
                continue
            s = etf_adj[tk].dropna()
            if len(s) < 65:
                continue
            tr = a17.multi_horizon_tsmom_signal(s)
            thr = -0.15 if (bname == "RATES" and cn10y_chg <= 0.15) else 0.0
            if tr > thr:
                cands.append((tk, tr, s))
        if not cands:
            continue
        cands.sort(key=lambda x: x[1], reverse=True)
        if bname in ("GLOBAL_QDII", "COMMODITY", "DIV_CB") and len(cands) > 2:
            cands = cands[:2]
        iv = {}
        for tk, tr, s in cands:
            v = float(s.pct_change().tail(60).std() * math.sqrt(252.0))
            iv[tk] = max(0.20, 0.55 + 0.65 * tr) / max(v if math.isfinite(v) else 0.15, 0.025)
        tot_iv = sum(iv.values())
        sw = {tk: val / tot_iv for tk, val in iv.items()}
        cols = list(sw.keys())
        rdf = etf_adj[cols].pct_change().tail(90).fillna(0.0)
        wv = np.array([sw[k] for k in cols], dtype=float)
        subw[bname] = sw
        srets[bname] = pd.Series(rdf.to_numpy(dtype=float) @ wv, index=rdf.index)
        avg_tr = sum(sw[tk] * tr for tk, tr, _ in cands)
        tilt = float(np.clip(0.65 + 0.55 * avg_tr, 0.30, 1.40))
        if bname == "GOLD":
            tilt *= gold_boost
        budgets[bname] = base_b * tilt

    if not srets:
        return {SAFE: 0.98}

    bnames = list(srets.keys())
    if len(bnames) == 1:
        bw = np.array([1.0])
    else:
        rmat_df = pd.DataFrame({b: srets[b] for b in bnames}).dropna(how="all").fillna(0.0)
        cov_b = a17.rmt_clean_cov(rmat_df.to_numpy(dtype=float), downside_wt=0.70)
        b_vec = np.array([budgets[b] for b in bnames], dtype=float)
        w_hrp = a17.solve_hrp_weights(cov_b)
        w_erc = a17.solve_erc_weights(cov_b, budgets=b_vec, max_w=max_bucket_w)
        bw = hrp_blend * w_hrp + (1.0 - hrp_blend) * w_erc
        # Enforce max_bucket_w on the blended result too!
        bw = eng._project_capped_simplex(bw, upper=max_bucket_w, total=1.0)

    raw: Dict[str, float] = {}
    for b, wb in zip(bnames, bw):
        for tk, wa in subw[b].items():
            raw[tk] = raw.get(tk, 0.0) + float(wb) * float(wa) * 0.98

    if rate_floor > 0 and bond_bull:
        bw_sum = sum(raw.get(b, 0.0) for b in ("511010.SH", "511260.SH", "511090.SH"))
        if bw_sum < rate_floor:
            need = rate_floor - bw_sum
            scale = (0.98 - need) / max(sum(raw.values()), 1e-6)
            raw = {k: v * scale for k, v in raw.items()}
            r_sw = build_duration_rates_sleeve(etf_adj, macro_st) if use_duration_rates else {"511260.SH": 1.0}
            for tk, wa in r_sw.items():
                raw[tk] = raw.get(tk, 0.0) + need * wa

    return eng._enforce_caps_and_prune(raw, theme_map)


def eval_net(label, adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, specs, cost1way=20.0, **kw):
    w, pend, dr, to_sum = {}, None, [], 0.0
    db = kw.pop("db", 0.04)
    for i, d in enumerate(bt_dates):
        cost = 0.0
        if pend is not None:
            nw = {tk: (pend.get(tk, 0.0) if (pend.get(tk, 0.0) == 0 or w.get(tk, 0.0) == 0 or abs(pend.get(tk, 0.0) - w.get(tk, 0.0)) >= db) else w.get(tk, 0.0)) for tk in set(w) | set(pend)}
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
            pr = sum(w[tk] * (float(all_px.loc[d, tk]) / float(all_px.loc[prev_d, tk]) - 1.0) for tk in w if tk in all_px.columns and pd.notna(all_px.loc[prev_d, tk]) and pd.notna(all_px.loc[d, tk]) and float(all_px.loc[prev_d, tk]) > 0)
            pr += max(0.0, 1.0 - sum(w.values())) * (RF_ANN / 252.0)
            dr.append((d, (1.0 + pr) * (1.0 - cost) - 1.0))
        if i == 0 or cal.is_month_end_session(d):
            pend = build_r4b_weights(adj_stk.loc[:d], amt_stk.loc[:d], etf_adj.loc[:d], a17.get_pit_snapshot(fund, d), a17.get_macro_state(macro, d), tmap, specs, **kw)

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
    print(f"{label:26s} | {rA:+6.1f}% | {cA:+5.2f}% | {vA:4.1f}% | {sA:5.3f} | {sorA:5.2f} | {mA:+6.2f}% | {calmar:4.2f} | {s1:4.2f} | {s2:4.2f} | {r26:+6.2f}% | {pos_y:2d}/{tot_y} | {ann_to:3.1f}")
    return {"label": label, "cagr": cA, "sharpe": sA, "mdd": mA, "s1": s1, "s2": s2, "by_y": by_y}


def main() -> int:
    arch = pd.read_csv(ROOT / "data" / "cn_history_10y.csv.gz", dtype={"date": str, "ticker": str})
    for col in ("close", "adj_close", "amount"):
        arch[col] = pd.to_numeric(arch[col], errors="coerce")
    arch["adj_close"] = arch["adj_close"].fillna(arch["close"])
    etf_set = au.ALL_ETF_CODES | ALL_EXTRA_ETFS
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

    # 1. Print standalone ETF building-block diagnostics first!
    print("=== STANDALONE ETF DIAGNOSTICS (9.2Y or available history, 0 cost) ===")
    b_ret = etf_adj["510300.SH"].loc[bt_dates[0]:].pct_change().dropna()
    for tk, nm in [
        ("510300.SH", "沪深300"), ("512100.SH", "中证1000"), ("159949.SZ", "创业板50"),
        ("512890.SH", "红利低波"), ("510880.SH", "红利ETF"), ("511380.SH", "可转债"),
        ("518880.SH", "黄金ETF"), ("511010.SH", "5Y国债"), ("511260.SH", "10Y国债"), ("511090.SH", "30Y国债"),
        ("159985.SZ", "豆粕ETF"), ("159980.SZ", "有色ETF"),
        ("513100.SH", "纳指ETF"), ("513500.SH", "标普500"), ("513030.SH", "德国DAX"), ("513520.SH", "日经225"),
    ]:
        if tk not in etf_adj.columns: continue
        s = etf_adj[tk].loc[bt_dates[0]:].dropna()
        if len(s) < 100: continue
        r = s.pct_change().dropna()
        yrs = len(r) / 242.0
        cagr = ((s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1) * 100
        vol = r.std() * math.sqrt(252) * 100
        sh = ((r.mean() - RF_ANN / 252) / r.std()) * math.sqrt(252)
        corr = r.corr(b_ret.reindex(r.index))
        print(f"  {tk} {nm:8s} ({yrs:4.1f}Y) | CAGR {cagr:+6.2f}% | Vol {vol:5.1f}% | Sharpe {sh:+5.2f} | Corr300 {corr:+.2f}")

    # 2. Orthogonal Zero-Fan Bucket Definitions
    DOM_CH4 = [
        ("RATES", ["511010.SH", "511260.SH", "511090.SH"], 0.25),
        ("GOLD", ["518880.SH"], 0.26),
        ("DIV_CB", ["512890.SH", "510880.SH", "515080.SH", "511380.SH"], 0.18),
        ("CN_CH4_STOCKS", [], 0.20),
        ("COMMODITY", ["159985.SZ", "159980.SZ", "159981.SZ"], 0.11),
    ]
    GLB_ETF = [
        ("RATES", ["511010.SH", "511260.SH", "511090.SH"], 0.24),
        ("GOLD", ["518880.SH"], 0.25),
        ("GLOBAL_QDII", ["513100.SH", "513500.SH", "513030.SH", "513520.SH"], 0.27),
        ("DIV_CB", ["512890.SH", "510880.SH", "515080.SH", "511380.SH"], 0.14),
        ("COMMODITY", ["159985.SZ", "159980.SZ", "159981.SZ"], 0.10),
    ]
    GLB_CH4 = [
        ("RATES", ["511010.SH", "511260.SH", "511090.SH"], 0.22),
        ("GOLD", ["518880.SH"], 0.24),
        ("GLOBAL_QDII", ["513100.SH", "513500.SH", "513030.SH", "513520.SH"], 0.24),
        ("CN_CH4_STOCKS", [], 0.16),
        ("DIV_CB", ["512890.SH", "510880.SH", "511380.SH"], 0.08),
        ("COMMODITY", ["159985.SZ", "159980.SZ", "159981.SZ"], 0.06),
    ]

    print(f"\n=== ROUND 4B ZERO-FAN PARETO FRONTIER (EXACT NET 40bps RT, 9.2Y, 1.0x) ===")
    print(f"{'Strategy':26s} | {'9.2Y':>7s} | {'CAGR':>6s} | {'Vol':>5s} | {'NetSh':>5s} | {'Sort':>5s} | {'MaxDD':>7s} | {'Calm':>4s} | {'H1':>4s} | {'H2':>4s} | {'2026':>7s} | {'PosY':>5s} | {'TO':>3s}")
    print("-" * 130)

    # Pure Domestic CH-4 + Duration Rates (0% QDII!) across Pareto (Balanced -> High-CAGR)
    eval_net("A18_DOM_CH4_DUR_BAL", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_CH4, hrp_blend=0.60, max_bucket_w=0.45, rate_floor=0.20, use_duration_rates=True, use_ch4=True)
    eval_net("A18_DOM_CH4_DUR_GRW", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_CH4, hrp_blend=0.25, max_bucket_w=0.35, rate_floor=0.15, use_duration_rates=True, use_ch4=True)
    eval_net("A18_DOM_CH4_DUR_MAX", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_CH4, hrp_blend=0.10, max_bucket_w=0.32, rate_floor=0.10, use_duration_rates=True, use_ch4=True, gold_boost=1.15)

    # Pure ETF Zero-Survivorship (100% RMB场内 ETF, 0% Single Stocks!) across Pareto
    eval_net("A18_GLB_ETF_DUR_BAL", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_ETF, hrp_blend=0.60, max_bucket_w=0.45, rate_floor=0.20, use_duration_rates=True)
    eval_net("A18_GLB_ETF_DUR_GRW", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_ETF, hrp_blend=0.20, max_bucket_w=0.35, rate_floor=0.15, use_duration_rates=True)
    eval_net("A18_GLB_ETF_DUR_MAX", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_ETF, hrp_blend=0.05, max_bucket_w=0.32, rate_floor=0.10, use_duration_rates=True, gold_boost=1.15)

    # Global + CH-4 PIT All-Weather across Pareto
    eval_net("A18_GLB_CH4_DUR_BAL", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_CH4, hrp_blend=0.60, max_bucket_w=0.45, rate_floor=0.20, use_duration_rates=True, use_ch4=True)
    eval_net("A18_GLB_CH4_DUR_GRW", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_CH4, hrp_blend=0.20, max_bucket_w=0.35, rate_floor=0.12, use_duration_rates=True, use_ch4=True)
    eval_net("A18_GLB_CH4_DUR_MAX", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_CH4, hrp_blend=0.05, max_bucket_w=0.32, rate_floor=0.10, use_duration_rates=True, use_ch4=True, gold_boost=1.15)

    print("\n=== 80bps DOUBLE-COST TORTURE CHECK (Best High-CAGR Champions) ===")
    eval_net("DOM_CH4_GRW_80BPS", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, DOM_CH4, cost1way=40.0, hrp_blend=0.25, max_bucket_w=0.35, rate_floor=0.15, use_duration_rates=True, use_ch4=True)
    eval_net("GLB_ETF_GRW_80BPS", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_ETF, cost1way=40.0, hrp_blend=0.20, max_bucket_w=0.35, rate_floor=0.15, use_duration_rates=True)
    eval_net("GLB_CH4_GRW_80BPS", adj_stk, amt_stk, etf_adj, all_px, fund, macro, tmap, bt_dates, GLB_CH4, cost1way=40.0, hrp_blend=0.20, max_bucket_w=0.35, rate_floor=0.12, use_duration_rates=True, use_ch4=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
