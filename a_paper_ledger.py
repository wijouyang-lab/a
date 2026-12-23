#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Strictly Causal T+1 A-Share Paper Trading Engine (CN-500000-001).

Active Live Paper Strategy: A20_STK_ALLWEATHER_55
Rules (100% A-Share Native):
  - Initial Capital: RMB ¥500,000.00 (1.0x zero leverage, 2% cash buffer)
  - Integer 100-share lots (1手 = 100股) for all A-share stocks & ETFs
  - Strictly causal T+1 next-session-open execution (zero look-ahead)
  - A-share transaction costs:
      * Commission: 0.025% (万2.5, min ¥5 per trade)
      * Stamp duty: 0.05% sell-only on stocks (0% on ETFs!)
      * Slippage:   15 bps (0.15%)
  - Limit-Up / Limit-Down execution guard:
      * Cannot buy if next-session open is already at limit-up (>= +9.8% / +19.8% for 300/688)
      * Cannot sell if next-session open is already at limit-down (<= -9.8% / -19.8%) — order stays pending
  - Risk guards:
      * Vol-adaptive trailing stop (12%-24% bull / 8%-16% bear, ETFs exempt) + 20-session cooldown
      * 3-day confirmed Bear-Purge on CSI 300 ETF (510300.SH) < SMA200 * 0.985
      * Month-end rebalance with 2% deadband

Modes:
  --mode scan      : Evaluate latest closing prices -> generate T+1 pending orders if rebalance/stop/init triggered
  --mode execute   : Execute eligible PENDING_NEXT_OPEN orders at next session's actual open price
  --mode mark      : Mark-to-market open positions at latest close, update equity history CSV
  --mode dashboard : Export dashboard/data/a_strategy.json for index.html
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import a_strategy_engine as eng
import a_universe as au
import cn_market_calendar as cal

ROOT = Path(__file__).resolve().parent
PRICE_FILE = ROOT / "quant_price_history_cn.csv"
UNIVERSE_FILE = ROOT / "cn_universe.csv"
POLICY_SIGNAL_FILE = ROOT / "dashboard" / "data" / "policy_signal.json"

PORTFOLIO_ID = "CN-500000-001"
INITIAL_CAPITAL = 500000.0
DEFAULT_STRATEGY_ID = "A20_STK_ALLWEATHER_55"

META_FILE = ROOT / "a_ledger_meta.json"
POS_FILE = ROOT / "a_ledger_positions.csv"
TXN_FILE = ROOT / "a_ledger_transactions.csv"
PENDING_FILE = ROOT / "a_ledger_pending_orders.csv"
HIST_FILE = ROOT / "a_ledger_history.csv"
REG_FILE = ROOT / "strategy_registry.json"
DASH_OUT = ROOT / "dashboard" / "data" / "a_strategy.json"

BJ_TZ = timezone(timedelta(hours=8))

COMMISSION_RATE = 0.00025
MIN_COMMISSION = 5.0
STAMP_DUTY_SELL = 0.0005  # stocks only
SLIPPAGE_BPS = 15.0
LOT_SIZE = 100
DEADBAND = 0.02
QDII_SWAP_PREMIUM_PCT = 4.0     # Swap to cheapest sister QDII ETF when premium >= +4%
QDII_SWAP_MIN_SAVE_PCT = 1.5    # Only swap if sister ETF saves >= 1.5% premium
QDII_BUBBLE_BLOCK_PCT = 8.0     # Block NEW buys when even cheapest sister QDII premium >= +8%

POS_COLS = [
    "ticker", "name", "industry", "is_etf", "shares", "entry_price",
    "entry_date", "peak_close", "stop_price", "last_price",
    "market_value", "unrealized_pnl", "unrealized_pnl_pct", "weight_pct", "status",
]
TXN_COLS = [
    "trade_id", "date", "ticker", "name", "side", "shares",
    "price", "gross_amount", "fee", "realized_pnl", "reason",
]
PENDING_COLS = [
    "order_id", "strategy_id", "signal_date", "created_at",
    "eligible_execution_date", "actual_execution_date", "ticker", "name",
    "side", "shares", "target_weight", "reference_price",
    "execution_price", "execution_status", "status", "reason",
]
HIST_COLS = [
    "date", "equity", "cash", "market_value", "positions_count",
    "return_pct", "regime", "policy_pulse",
]


def now_bj_iso() -> str:
    return datetime.now(BJ_TZ).replace(microsecond=0).isoformat()


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _sanitize_json(obj: object) -> object:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json(v) for v in obj]
    return obj


def save_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_sanitize_json(obj), indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def load_universe_meta(path: Path = UNIVERSE_FILE) -> Tuple[Dict[str, dict], Dict[str, str]]:
    stock_meta: Dict[str, dict] = {}
    theme_map: Dict[str, str] = {}
    for code, name, ind in au.SEED_ASHARE_STOCKS:
        th = au.map_industry_to_policy_theme(ind)
        stock_meta[code] = {"name": name, "industry": ind, "policy_theme": th}
        theme_map[code] = th
    if path.exists():
        try:
            df = pd.read_csv(path)
            for _, r in df.iterrows():
                c = str(r.get("ts_code") or "").strip().upper()
                if not c:
                    continue
                ind = str(r.get("industry") or "")
                th = str(r.get("policy_theme") or au.map_industry_to_policy_theme(ind))
                stock_meta[c] = {
                    "name": str(r.get("name") or c),
                    "industry": ind,
                    "policy_theme": th,
                }
                theme_map[c] = th
        except Exception:
            pass
    return stock_meta, theme_map


def load_price_matrices(price_file: Path = PRICE_FILE) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return (adj_close_stk, raw_close_all, raw_open_all, amount_stk, etf_adj_close, pct_chg_all)."""
    if not price_file.exists():
        empty = pd.DataFrame()
        return empty, empty, empty, empty, empty, empty
    df = pd.read_csv(price_file, dtype={"date": str, "ticker": str})
    if df.empty:
        empty = pd.DataFrame()
        return empty, empty, empty, empty, empty, empty
    for col in ("open", "close", "adj_close", "amount", "pct_chg"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["adj_close"] = df["adj_close"].fillna(df["close"])
    df = df.dropna(subset=["date", "ticker", "close"]).sort_values(["date", "ticker"])

    etf_mask = df["ticker"].isin(au.ALL_ETF_CODES)
    stk_df = df[~etf_mask]
    etf_df = df[etf_mask]

    adj_close_stk = stk_df.pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
    amount_stk = stk_df.pivot_table(index="date", columns="ticker", values="amount", aggfunc="last").sort_index().fillna(0.0)
    etf_adj_close = etf_df.pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()

    raw_close_all = df.pivot_table(index="date", columns="ticker", values="close", aggfunc="last").sort_index()
    raw_open_all = df.pivot_table(index="date", columns="ticker", values="open", aggfunc="last").sort_index()
    pct_chg_all = df.pivot_table(index="date", columns="ticker", values="pct_chg", aggfunc="last").sort_index()
    return adj_close_stk, raw_close_all, raw_open_all, amount_stk, etf_adj_close, pct_chg_all


def calc_fee(ticker: str, side: str, gross_amount: float) -> float:
    comm = max(MIN_COMMISSION, gross_amount * COMMISSION_RATE)
    stamp = (gross_amount * STAMP_DUTY_SELL) if (side.upper() == "SELL" and not au.is_etf(ticker)) else 0.0
    return round(comm + stamp, 2)


def round_lots(raw_shares: float) -> int:
    if raw_shares <= 0 or not math.isfinite(raw_shares):
        return 0
    return int(math.floor(raw_shares / LOT_SIZE)) * LOT_SIZE


def init_meta_if_missing(meta_path: Path = META_FILE) -> dict:
    meta = load_json(meta_path)
    if meta and isinstance(meta, dict):
        return meta
    meta = {
        "portfolio_id": PORTFOLIO_ID,
        "strategy_id": DEFAULT_STRATEGY_ID,
        "currency": "CNY",
        "initial_capital": INITIAL_CAPITAL,
        "cash": INITIAL_CAPITAL,
        "equity": INITIAL_CAPITAL,
        "realized_pnl": 0.0,
        "return_pct": 0.0,
        "effective_date": cal.today_bj_str(),
        "last_signal_date": None,
        "last_trade_date": None,
        "last_mark_date": None,
        "last_update": now_bj_iso(),
        "regime": "INITIALIZING",
        "cooldowns": {},
        "last_signals": {},
        "last_target_weights": {},
    }
    save_json(meta_path, meta)
    return meta


def load_df(path: Path, cols: List[str]) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=cols)
    try:
        df = pd.read_csv(path, dtype=str)
        for c in cols:
            if c not in df.columns:
                df[c] = ""
        return df[cols]
    except Exception:
        return pd.DataFrame(columns=cols)


def save_df(path: Path, df: pd.DataFrame, cols: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    df[cols].to_csv(path, index=False, encoding="utf-8-sig")


def apply_qdii_premium_guardrail(
    target_w: Dict[str, float],
    etf_premiums: List[dict],
    cur_pos: Dict[str, dict],
    tradable_tickers: Optional[set] = None,
) -> Tuple[Dict[str, float], List[str]]:
    """Live execution guardrail: swap high-premium QDII ETFs to cheapest same-index sister ETF,
    and block NEW buys (>+8% bubble premium) by parking safely in 30Y China Bond + Gold.
    Never alters 10Y historical backtests (live scan only).
    """
    if not etf_premiums or not target_w:
        return dict(target_w), []
    prem_map = {str(x.get("ticker") or "").upper(): float(x.get("premium_pct")) for x in etf_premiums if x.get("ticker") and x.get("premium_pct") is not None}
    if not prem_map:
        return dict(target_w), []

    tk_to_group: Dict[str, Tuple[str, List[str]]] = {}
    for gname, members in au.QDII_SISTER_GROUPS.items():
        for m in members:
            tk_to_group[m.upper()] = (gname, [x.upper() for x in members])

    out = dict(target_w)
    notes: List[str] = []
    for tk in list(target_w.keys()):
        tku = tk.upper()
        w = float(out.get(tku, 0.0))
        if w <= 0 or tku not in tk_to_group or tku not in prem_map:
            continue
        cur_p = prem_map[tku]
        if cur_p < QDII_SWAP_PREMIUM_PCT:
            continue
        gname, members = tk_to_group[tku]
        # Candidate sister ETFs that have both live premium data and price history
        cands = [
            (m, prem_map[m]) for m in members
            if m in prem_map and (tradable_tickers is None or m in tradable_tickers)
        ]
        if not cands:
            cands = [(tku, cur_p)]
        best_tk, best_p = min(cands, key=lambda x: x[1])

        # Already held? Allow keeping existing position if no cheaper sister saves >= 1.5%
        already_held = tku in cur_pos and int(cur_pos[tku].get("shares", 0)) > 0
        if best_p >= QDII_BUBBLE_BLOCK_PCT and not already_held:
            # Extreme retail bubble across ALL sister ETFs -> block new buy, park in 30Y Bond + Gold
            del out[tku]
            out["511090.SH"] = round(out.get("511090.SH", 0.0) + w * 0.50, 4)
            out["518880.SH"] = round(out.get("518880.SH", 0.0) + w * 0.50, 4)
            notes.append(
                f"拦截高溢价新买：{gname}全系溢价≥+{QDII_BUBBLE_BLOCK_PCT:.0f}%（最低 {best_tk} +{best_p:.2f}%），"
                f"原 {tku}({w*100:.1f}%) 暂泊 30年国债+黄金"
            )
        elif best_tk != tku and (cur_p - best_p) >= QDII_SWAP_MIN_SAVE_PCT and not already_held:
            del out[tku]
            out[best_tk] = round(out.get(best_tk, 0.0) + w, 4)
            notes.append(
                f"低溢价择优替换：{gname} 由 {tku}(+{cur_p:.2f}%) 自动切换为 {best_tk}(+{best_p:.2f}%)，节省溢价 {cur_p - best_p:.2f}%"
            )
    return out, notes


def apply_lot_affordability_filter(
    target_w: Dict[str, float],
    raw_close: pd.DataFrame,
    equity: float,
    cur_pos: Dict[str, dict],
    stock_meta: Dict[str, dict],
    max_single_stock: float = 0.10,
) -> Tuple[Dict[str, float], List[str]]:
    """Live-execution 1-lot (100 shares) affordability filter for high-price A-share stocks.

    On a ¥500k account, a stock like 600519.SH (~¥1,450/sh -> ¥145,000 per 100-share lot)
    exceeds both its target budget (~¥39k) and the 10% single-stock cap (¥50k), which would
    otherwise leave ~7-8% idle cash. This filter drops unaffordable unheld stocks and
    redistributes their weight pro-rata among remaining affordable A-share stocks (respecting
    the single-stock cap), falling back to 515080.SH / 511090.SH only if all stocks hit cap.
    """
    out = dict(target_w)
    notes: List[str] = []
    if equity <= 0 or raw_close.empty:
        return out, notes

    freed_w = 0.0
    dropped: set = set()
    for tk, w in list(out.items()):
        if w <= 0 or au.is_etf(tk) or tk in cur_pos:
            continue
        if tk not in raw_close.columns or raw_close[tk].dropna().empty:
            continue
        px = float(raw_close[tk].dropna().iloc[-1])
        if px <= 0:
            continue
        min_lot_cost = LOT_SIZE * px
        target_budget = equity * w
        if min_lot_cost > target_budget:
            del out[tk]
            dropped.add(tk)
            freed_w += w
            nm = au.get_asset_name(tk, stock_meta)
            notes.append(
                f"单手门槛过滤：{tk}({nm}) 1手(100股)约¥{min_lot_cost:,.0f} 超出目标预算¥{target_budget:,.0f}，"
                f"原权重 {w*100:.1f}% 自动再分配至其余可买A股龙头"
            )

    if freed_w <= 1e-6:
        return out, notes

    # Water-fill redistribution to remaining affordable non-ETF stocks up to max_single_stock
    rem = freed_w
    for _ in range(8):
        if rem <= 1e-6:
            break
        elig = [
            tk for tk, w in out.items()
            if (not au.is_etf(tk)) and w > 0 and w < max_single_stock - 1e-6
        ]
        if not elig:
            break
        tot_elig = sum(out[tk] for tk in elig)
        if tot_elig <= 0:
            break
        distributed = 0.0
        for tk in elig:
            add = rem * (out[tk] / tot_elig)
            room = max(0.0, max_single_stock - out[tk])
            used = min(add, room)
            out[tk] += used
            distributed += used
        if distributed <= 1e-9:
            break
        rem -= distributed

    if rem > 1e-4:
        for fb in ("515080.SH", "512890.SH", "511090.SH"):
            if fb in raw_close.columns and not raw_close[fb].dropna().empty:
                out[fb] = out.get(fb, 0.0) + rem
                rem = 0.0
                break
    return out, notes


def run_scan(root: Path = ROOT, force_rebalance: bool = False) -> dict:
    """Generate T+1 next-open pending orders based on latest closing signals."""
    meta_p, pos_p, pend_p = root / "a_ledger_meta.json", root / "a_ledger_positions.csv", root / "a_ledger_pending_orders.csv"
    price_p, uni_p = root / "quant_price_history_cn.csv", root / "cn_universe.csv"
    pol_p = root / "dashboard" / "data" / "policy_signal.json"

    meta = init_meta_if_missing(meta_p)
    stock_meta, theme_map = load_universe_meta(uni_p)
    adj_stk, raw_close, _, amt_stk, etf_adj, _ = load_price_matrices(price_p)
    if raw_close.empty:
        print("[WARN] No price history available; scan skipped.")
        return meta

    asof = str(raw_close.index[-1])
    next_exec = cal.next_trading_day(asof)
    pol_sig = load_json(pol_p, default={})
    strategy_id = str(meta.get("strategy_id") or DEFAULT_STRATEGY_ID)

    target_w, diag = eng.compute_a_targets(
        adj_stk, amt_stk, etf_adj, theme_map,
        mode=strategy_id, policy_signal=pol_sig,
    )

    pos_df = load_df(pos_p, POS_COLS)
    open_pos = pos_df[pos_df["status"].str.upper() == "OPEN"] if not pos_df.empty else pos_df
    pend_df = load_df(pend_p, PENDING_COLS)
    existing_pending = pend_df[pend_df["status"] == "PENDING_NEXT_OPEN"] if not pend_df.empty else pend_df

    # Compute current portfolio equity & weights
    cash = float(meta.get("cash", INITIAL_CAPITAL))
    equity = cash
    cur_pos: Dict[str, dict] = {}
    for _, r in open_pos.iterrows():
        tk = str(r["ticker"]).upper()
        sh = int(float(r["shares"] or 0))
        if sh <= 0:
            continue
        px = float(raw_close[tk].dropna().iloc[-1]) if tk in raw_close.columns and not raw_close[tk].dropna().empty else float(r["last_price"] or r["entry_price"] or 0)
        mv = sh * px
        equity += mv
        cur_pos[tk] = {
            "shares": sh,
            "entry_price": float(r["entry_price"] or px),
            "peak_close": max(float(r["peak_close"] or px), px),
            "stop_price": float(r["stop_price"] or 0.0),
            "last_price": px,
            "mv": mv,
        }

    # Apply live QDII low-premium substitution & >8% bubble-buy guardrail (live scan only!)
    prev_dash = load_json(root / "dashboard" / "data" / "a_strategy.json", default={}) or {}
    target_w, qdii_notes = apply_qdii_premium_guardrail(
        target_w,
        prev_dash.get("etf_premiums") or [],
        cur_pos,
        tradable_tickers=set(raw_close.columns),
    )
    diag["qdii_guardrail_notes"] = qdii_notes
    if qdii_notes:
        for n in qdii_notes:
            print(f"[QDII Guardrail] {n}")

    # Apply live 100-share lot affordability filter (e.g. ¥145k/lot Maotai on ¥500k account)
    target_w, lot_notes = apply_lot_affordability_filter(
        target_w, raw_close, equity, cur_pos, stock_meta, max_single_stock=0.10
    )
    diag["lot_filter_notes"] = lot_notes
    if lot_notes:
        for n in lot_notes:
            print(f"[Lot Filter] {n}")

    # Recompute post-guardrail stock/ETF/sector diagnostics so dashboard risk budget matches live orders
    stk_sum = sum(v for k, v in target_w.items() if not au.is_etf(k))
    etf_sum = sum(v for k, v in target_w.items() if au.is_etf(k))
    sec_w: Dict[str, float] = {}
    for k, v in target_w.items():
        if not au.is_etf(k):
            th = theme_map.get(k, "其他行业")
            sec_w[th] = sec_w.get(th, 0.0) + v
    diag["stock_weight_pct"] = round(stk_sum * 100.0, 2)
    diag["etf_weight_pct"] = round(etf_sum * 100.0, 2)
    diag["cash_weight_pct"] = round(max(0.0, 1.0 - stk_sum - etf_sum) * 100.0, 2)
    diag["sector_weights_pct"] = {k: round(v * 100.0, 1) for k, v in sorted(sec_w.items(), key=lambda x: -x[1])}
    diag["max_single_stock_pct"] = round(max((v for k, v in target_w.items() if not au.is_etf(k)), default=0.0) * 100.0, 2)
    diag["max_single_sector_pct"] = round(max(sec_w.values(), default=0.0) * 100.0, 2)

    is_initial = len(cur_pos) == 0 and len(existing_pending) == 0
    is_month_end = cal.is_month_end_session(asof)
    is_bimonthly = strategy_id in ("A18_GLB_SOFT_ERC", "A18_GLB_HIGH_CAGR") or strategy_id.startswith(("A19_", "A20_"))
    is_rebal_session = is_month_end and ((not is_bimonthly) or (int(asof[5:7]) % 2 == 1))
    is_bear_purge = (not strategy_id.startswith(("A18_", "A19_", "A20_"))) and (not bool(diag["is_bull"])) and any(not au.is_etf(tk) for tk in cur_pos)
    eff_deadband = 0.05 if strategy_id.startswith(("A18_", "A19_")) else (0.04 if strategy_id.startswith("A17_") else (0.03 if strategy_id.startswith("A20_") else DEADBAND))

    # Check daily trailing stops on open stock positions
    cooldowns: Dict[str, int] = dict(meta.get("cooldowns") or {})
    stop_tickers: List[str] = []
    for tk, info in cur_pos.items():
        if au.is_etf(tk):
            continue
        sp = info["stop_price"]
        if sp > 0 and info["last_price"] <= sp:
            stop_tickers.append(tk)
            cooldowns[tk] = 20

    new_orders: List[dict] = []
    # Cancel stale unexecuted orders for the same signal date before emitting fresh ones
    if not pend_df.empty:
        pend_df = pend_df[~((pend_df["status"] == "PENDING_NEXT_OPEN") & (pend_df["signal_date"] == asof))].copy()

    def _add_order(tk: str, side: str, shares: int, tw: float, ref_px: float, reason: str):
        oid = f"CN-{asof.replace('-', '')}-{tk.split('.')[0]}-{side[0]}"
        new_orders.append({
            "order_id": oid,
            "strategy_id": strategy_id,
            "signal_date": asof,
            "created_at": now_bj_iso(),
            "eligible_execution_date": next_exec,
            "actual_execution_date": "",
            "ticker": tk,
            "name": au.get_asset_name(tk, stock_meta),
            "side": side,
            "shares": str(shares),
            "target_weight": f"{tw:.4f}",
            "reference_price": f"{ref_px:.4f}",
            "execution_price": "",
            "execution_status": "QUEUED",
            "status": "PENDING_NEXT_OPEN",
            "reason": reason,
        })

    if force_rebalance or is_initial or is_rebal_session or is_bear_purge:
        reason_tag = (
            "初始建仓" if is_initial else
            ("熊市3日确认清仓切换避险" if is_bear_purge else ("双月策略再平衡" if is_bimonthly else "月末策略再平衡"))
        )
        # Filter out cooldown stocks from buys
        eff_target = {k: v for k, v in target_w.items() if cooldowns.get(k, 0) <= 0}
        # Sells first, then buys
        all_tks = sorted(set(cur_pos.keys()) | set(eff_target.keys()))
        for tk in all_tks:
            tw = float(eff_target.get(tk, 0.0))
            cur_sh = cur_pos.get(tk, {}).get("shares", 0)
            cur_w = (cur_pos.get(tk, {}).get("mv", 0.0) / equity) if equity > 0 else 0.0
            if tk not in raw_close.columns or raw_close[tk].dropna().empty:
                continue
            ref_px = float(raw_close[tk].dropna().iloc[-1])
            if ref_px <= 0:
                continue
            if tw == 0.0 and cur_sh > 0:
                _add_order(tk, "SELL", cur_sh, 0.0, ref_px, reason_tag)
            elif (cur_sh == 0 and tw > 0.0) or abs(tw - cur_w) >= eff_deadband:
                tgt_sh = round_lots((equity * tw) / ref_px)
                diff = tgt_sh - cur_sh
                if diff <= -LOT_SIZE:
                    _add_order(tk, "SELL", abs(diff), tw, ref_px, reason_tag)
                elif diff >= LOT_SIZE:
                    _add_order(tk, "BUY", diff, tw, ref_px, reason_tag)
    elif stop_tickers:
        for tk in stop_tickers:
            info = cur_pos[tk]
            _add_order(tk, "SELL", info["shares"], 0.0, info["last_price"], "波动自适应移动止损触发")

    if new_orders:
        pend_df = pd.concat([pend_df, pd.DataFrame(new_orders, columns=PENDING_COLS)], ignore_index=True)
        save_df(pend_p, pend_df, PENDING_COLS)
        print(f"[Scan] Generated {len(new_orders)} T+1 orders for {next_exec} open ({strategy_id}, {diag['regime']})")
    else:
        print(f"[Scan] No new orders on {asof} ({strategy_id}, {diag['regime']})")

    meta["last_signal_date"] = asof
    meta["last_update"] = now_bj_iso()
    meta["regime"] = diag["regime"]
    meta["cooldowns"] = {k: v for k, v in cooldowns.items() if v > 0}
    meta["last_signals"] = diag
    meta["last_target_weights"] = target_w
    save_json(meta_p, meta)
    return meta


def run_execute(root: Path = ROOT, allow_intraday_open: bool = False) -> dict:
    """Execute eligible PENDING_NEXT_OPEN orders at actual next-session open price with A-share rules."""
    meta_p, pos_p = root / "a_ledger_meta.json", root / "a_ledger_positions.csv"
    txn_p, pend_p = root / "a_ledger_transactions.csv", root / "a_ledger_pending_orders.csv"
    price_p, uni_p = root / "quant_price_history_cn.csv", root / "cn_universe.csv"
    hist_p = root / "a_ledger_history.csv"

    meta = init_meta_if_missing(meta_p)
    stock_meta, _ = load_universe_meta(uni_p)
    adj_stk, raw_close, raw_open, _, _, _ = load_price_matrices(price_p)
    if raw_open.empty:
        return meta

    pend_df = load_df(pend_p, PENDING_COLS)
    if pend_df.empty:
        return meta

    open_orders = pend_df[pend_df["status"] == "PENDING_NEXT_OPEN"].copy()
    if open_orders.empty:
        return meta

    pos_df = load_df(pos_p, POS_COLS)
    txn_df = load_df(txn_p, TXN_COLS)

    # Load open positions into dict
    positions: Dict[str, dict] = {}
    for _, r in pos_df.iterrows():
        if str(r.get("status") or "").upper() != "OPEN":
            continue
        tk = str(r["ticker"]).upper()
        positions[tk] = {
            "ticker": tk,
            "name": str(r["name"] or au.get_asset_name(tk, stock_meta)),
            "industry": str(r["industry"] or stock_meta.get(tk, {}).get("policy_theme") or ("ETF" if au.is_etf(tk) else "")),
            "is_etf": au.is_etf(tk),
            "shares": int(float(r["shares"] or 0)),
            "entry_price": float(r["entry_price"] or 0.0),
            "entry_date": str(r["entry_date"] or ""),
            "peak_close": float(r["peak_close"] or r["entry_price"] or 0.0),
            "stop_price": float(r["stop_price"] or 0.0),
            "last_price": float(r["last_price"] or r["entry_price"] or 0.0),
        }

    cash = float(meta.get("cash", INITIAL_CAPITAL))
    realized_pnl = float(meta.get("realized_pnl", 0.0))
    latest_date = str(raw_open.index[-1])
    avail_dates = list(raw_open.index.astype(str))
    is_bull = bool((meta.get("last_signals") or {}).get("is_bull", True))

    # Optional intraday real-09:30 open execution (when today has opened but 15:00 EOD bar is not written yet)
    today_bj = cal.today_bj_str()
    intraday_quotes: Dict[str, dict] = {}
    if allow_intraday_open and today_bj > latest_date and cal.is_trading_day(today_bj):
        try:
            from dashboard.refresh_intraday_cn import fetch_tencent_quotes
            need_tks = sorted(set(open_orders["ticker"].astype(str).str.upper()) | set(positions.keys()))
            intraday_quotes = fetch_tencent_quotes(need_tks)
        except Exception as e:
            print(f"[WARN] Intraday open fetch failed: {e}")

    # Execute SELL orders before BUY orders so proceeds fund buys
    open_orders["_side_rank"] = open_orders["side"].apply(lambda s: 0 if str(s).upper() == "SELL" else 1)
    open_orders = open_orders.sort_values(["eligible_execution_date", "_side_rank"])
    new_txns: List[dict] = []

    for idx, ord_row in open_orders.iterrows():
        elig = str(ord_row["eligible_execution_date"])
        tk = str(ord_row["ticker"]).upper()
        side = str(ord_row["side"]).upper()
        req_shares = int(float(ord_row["shares"] or 0))

        use_rt_open = (
            allow_intraday_open
            and elig <= today_bj
            and elig > latest_date
            and tk in intraday_quotes
            and float(intraday_quotes[tk].get("open") or 0.0) > 0
        )
        if use_rt_open:
            exec_date = today_bj
            open_px = float(intraday_quotes[tk]["open"])
            prev_c_val = float(intraday_quotes[tk].get("prev_close") or 0.0)
        else:
            if elig > latest_date:
                continue
            exec_date = next((d for d in avail_dates if d >= elig), None)
            if not exec_date:
                continue
            if tk not in raw_open.columns or pd.isna(raw_open.loc[exec_date, tk]):
                continue
            open_px = float(raw_open.loc[exec_date, tk])
            prev_idx = avail_dates.index(exec_date) - 1
            prev_c_val = 0.0
            if prev_idx >= 0 and tk in raw_close.columns and pd.notna(raw_close.loc[avail_dates[prev_idx], tk]):
                prev_c_val = float(raw_close.loc[avail_dates[prev_idx], tk])
        if open_px <= 0:
            continue

        # Limit-up / Limit-down open guard vs prior session close
        if prev_c_val > 0:
            open_ret = open_px / prev_c_val - 1.0
            lim = au.get_limit_pct(tk) - 0.003
            if side == "BUY" and open_ret >= lim:
                pend_df.loc[idx, "execution_status"] = "BLOCKED_LIMIT_UP"
                continue
            if side == "SELL" and open_ret <= -lim:
                pend_df.loc[idx, "execution_status"] = "BLOCKED_LIMIT_DOWN"
                continue

        slip = SLIPPAGE_BPS / 10000.0
        fill_px = round(open_px * (1.0 + slip if side == "BUY" else 1.0 - slip), 4)

        if side == "SELL":
            cur = positions.get(tk)
            if not cur or cur["shares"] <= 0:
                pend_df.loc[idx, "status"] = "CANCELLED"
                pend_df.loc[idx, "execution_status"] = "NO_POSITION"
                continue
            # Strictly enforce A-share T+1: cannot sell shares bought on exec_date
            if cur["entry_date"] == exec_date:
                pend_df.loc[idx, "execution_status"] = "DEFERRED_T1"
                continue
            sell_sh = min(cur["shares"], req_shares)
            gross = sell_sh * fill_px
            fee = calc_fee(tk, "SELL", gross)
            pnl = (fill_px - cur["entry_price"]) * sell_sh - fee
            cash += gross - fee
            realized_pnl += pnl
            cur["shares"] -= sell_sh
            if cur["shares"] <= 0:
                positions.pop(tk, None)
            pend_df.loc[idx, "actual_execution_date"] = exec_date
            pend_df.loc[idx, "execution_price"] = f"{fill_px:.4f}"
            pend_df.loc[idx, "execution_status"] = "FILLED"
            pend_df.loc[idx, "status"] = "FILLED"
            new_txns.append({
                "trade_id": f"T-{exec_date.replace('-', '')}-{tk.split('.')[0]}-S",
                "date": exec_date, "ticker": tk, "name": au.get_asset_name(tk, stock_meta),
                "side": "SELL", "shares": str(sell_sh), "price": f"{fill_px:.4f}",
                "gross_amount": f"{gross:.2f}", "fee": f"{fee:.2f}",
                "realized_pnl": f"{pnl:.2f}", "reason": str(ord_row["reason"]),
            })
        elif side == "BUY":
            max_afford = round_lots((cash * 0.998) / fill_px)
            buy_sh = min(req_shares, max_afford)
            if buy_sh < LOT_SIZE:
                pend_df.loc[idx, "status"] = "CANCELLED"
                pend_df.loc[idx, "execution_status"] = "INSUFFICIENT_CASH_FOR_1_LOT"
                continue
            gross = buy_sh * fill_px
            fee = calc_fee(tk, "BUY", gross)
            if gross + fee > cash:
                buy_sh = max(0, buy_sh - LOT_SIZE)
                if buy_sh < LOT_SIZE:
                    pend_df.loc[idx, "status"] = "CANCELLED"
                    continue
                gross = buy_sh * fill_px
                fee = calc_fee(tk, "BUY", gross)
            cash -= (gross + fee)

            # Compute initial vol-adaptive stop for stocks
            stop_px = 0.0
            if not au.is_etf(tk) and tk in adj_stk.columns:
                v60 = float(adj_stk[tk].pct_change().tail(60).std() * math.sqrt(252.0))
                stop_px = round(fill_px * eng.vol_adaptive_stop_ratio(v60, is_bull), 4)
            elif not au.is_etf(tk):
                stop_px = round(fill_px * 0.85, 4)

            if tk in positions:
                cur = positions[tk]
                tot_sh = cur["shares"] + buy_sh
                cur["entry_price"] = round((cur["entry_price"] * cur["shares"] + fill_px * buy_sh) / tot_sh, 4)
                cur["shares"] = tot_sh
                cur["peak_close"] = max(cur["peak_close"], fill_px)
                if stop_px > 0:
                    cur["stop_price"] = max(cur["stop_price"], stop_px)
            else:
                positions[tk] = {
                    "ticker": tk,
                    "name": au.get_asset_name(tk, stock_meta),
                    "industry": stock_meta.get(tk, {}).get("policy_theme") or (au.ETF_MAP[tk].theme if tk in au.ETF_MAP else ""),
                    "is_etf": au.is_etf(tk),
                    "shares": buy_sh,
                    "entry_price": fill_px,
                    "entry_date": exec_date,
                    "peak_close": fill_px,
                    "stop_price": stop_px,
                    "last_price": fill_px,
                }
            pend_df.loc[idx, "actual_execution_date"] = exec_date
            pend_df.loc[idx, "execution_price"] = f"{fill_px:.4f}"
            pend_df.loc[idx, "execution_status"] = "FILLED"
            pend_df.loc[idx, "status"] = "FILLED"
            new_txns.append({
                "trade_id": f"T-{exec_date.replace('-', '')}-{tk.split('.')[0]}-B",
                "date": exec_date, "ticker": tk, "name": au.get_asset_name(tk, stock_meta),
                "side": "BUY", "shares": str(buy_sh), "price": f"{fill_px:.4f}",
                "gross_amount": f"{gross:.2f}", "fee": f"{fee:.2f}",
                "realized_pnl": "0.00", "reason": str(ord_row["reason"]),
            })

    if new_txns:
        txn_df = pd.concat([txn_df, pd.DataFrame(new_txns, columns=TXN_COLS)], ignore_index=True)
        save_df(txn_p, txn_df, TXN_COLS)
        meta["last_trade_date"] = new_txns[-1]["date"]
        print(f"[Execute] Filled {len(new_txns)} A-share T+1 orders.")

    save_df(pend_p, pend_df, PENDING_COLS)

    # Persist positions snapshot (mark with live intraday price if executed via --intraday-open)
    total_mv = 0.0
    for tk, p in positions.items():
        if intraday_quotes and tk in intraday_quotes and float(intraday_quotes[tk].get("price") or 0.0) > 0:
            p["last_price"] = float(intraday_quotes[tk]["price"])
        total_mv += p["shares"] * p["last_price"]
    est_eq = cash + total_mv
    out_rows = []
    for tk, p in sorted(positions.items()):
        mv = p["shares"] * p["last_price"]
        upnl = (p["last_price"] - p["entry_price"]) * p["shares"]
        upct = (p["last_price"] / p["entry_price"] - 1.0) * 100.0 if p["entry_price"] > 0 else 0.0
        wt = (mv / est_eq * 100.0) if est_eq > 0 else 0.0
        out_rows.append({
            "ticker": tk, "name": p["name"], "industry": p["industry"],
            "is_etf": "1" if p["is_etf"] else "0", "shares": str(p["shares"]),
            "entry_price": f"{p['entry_price']:.4f}", "entry_date": p["entry_date"],
            "peak_close": f"{p['peak_close']:.4f}", "stop_price": f"{p['stop_price']:.4f}",
            "last_price": f"{p['last_price']:.4f}", "market_value": f"{mv:.2f}",
            "unrealized_pnl": f"{upnl:.2f}", "unrealized_pnl_pct": f"{upct:.2f}",
            "weight_pct": f"{wt:.2f}", "status": "OPEN",
        })
    save_df(pos_p, pd.DataFrame(out_rows, columns=POS_COLS), POS_COLS)

    meta["cash"] = round(cash, 2)
    meta["equity"] = round(est_eq, 2)
    meta["return_pct"] = round((est_eq / INITIAL_CAPITAL - 1.0) * 100.0, 2)
    meta["realized_pnl"] = round(realized_pnl, 2)
    meta["last_update"] = now_bj_iso()
    if intraday_quotes and new_txns:
        meta["last_mark_date"] = today_bj
        hist_df = load_df(hist_p, HIST_COLS)
        hist_df = hist_df[hist_df["date"] != today_bj].copy()
        new_h = pd.DataFrame([{
            "date": today_bj,
            "equity": f"{est_eq:.2f}",
            "cash": f"{cash:.2f}",
            "market_value": f"{total_mv:.2f}",
            "positions_count": str(len(out_rows)),
            "return_pct": f"{meta['return_pct']:.2f}",
            "regime": str(meta.get("regime") or ""),
            "policy_pulse": str((meta.get("last_signals") or {}).get("policy_pulse_score") or 50.0),
        }], columns=HIST_COLS)
        hist_df = pd.concat([hist_df, new_h], ignore_index=True).sort_values("date")
        save_df(hist_p, hist_df, HIST_COLS)
    save_json(meta_p, meta)
    return meta


def run_mark(root: Path = ROOT) -> dict:
    """Mark all open positions to latest close, update trailing stops & equity history."""
    meta_p, pos_p, hist_p = root / "a_ledger_meta.json", root / "a_ledger_positions.csv", root / "a_ledger_history.csv"
    price_p = root / "quant_price_history_cn.csv"

    meta = init_meta_if_missing(meta_p)
    adj_stk, raw_close, _, _, _, _ = load_price_matrices(price_p)
    if raw_close.empty:
        return meta

    asof = str(raw_close.index[-1])
    pos_df = load_df(pos_p, POS_COLS)
    cash = float(meta.get("cash", INITIAL_CAPITAL))
    is_bull = bool((meta.get("last_signals") or {}).get("is_bull", True))

    # Decrement cooldown counters once per new mark date
    if meta.get("last_mark_date") != asof:
        cd = dict(meta.get("cooldowns") or {})
        meta["cooldowns"] = {k: int(v) - 1 for k, v in cd.items() if int(v) > 1}

    total_mv = 0.0
    updated_rows = []
    for _, r in pos_df.iterrows():
        if str(r.get("status") or "").upper() != "OPEN":
            continue
        tk = str(r["ticker"]).upper()
        sh = int(float(r["shares"] or 0))
        if sh <= 0:
            continue
        ep = float(r["entry_price"] or 0.0)
        lp = float(raw_close[tk].dropna().iloc[-1]) if (tk in raw_close.columns and not raw_close[tk].dropna().empty) else float(r["last_price"] or ep)
        peak = max(float(r["peak_close"] or lp), lp)
        sp = float(r["stop_price"] or 0.0)
        if not au.is_etf(tk) and tk in adj_stk.columns:
            v60 = float(adj_stk[tk].pct_change().tail(60).std() * math.sqrt(252.0))
            new_sp = round(peak * eng.vol_adaptive_stop_ratio(v60, is_bull), 4)
            sp = max(sp, new_sp)
        mv = sh * lp
        total_mv += mv
        upnl = (lp - ep) * sh
        upct = (lp / ep - 1.0) * 100.0 if ep > 0 else 0.0
        updated_rows.append({
            "ticker": tk, "name": r["name"], "industry": r["industry"],
            "is_etf": r["is_etf"], "shares": str(sh),
            "entry_price": f"{ep:.4f}", "entry_date": r["entry_date"],
            "peak_close": f"{peak:.4f}", "stop_price": f"{sp:.4f}",
            "last_price": f"{lp:.4f}", "market_value": f"{mv:.2f}",
            "unrealized_pnl": f"{upnl:.2f}", "unrealized_pnl_pct": f"{upct:.2f}",
            "weight_pct": "0.00", "status": "OPEN",
        })

    equity = round(cash + total_mv, 2)
    for row in updated_rows:
        wt = (float(row["market_value"]) / equity * 100.0) if equity > 0 else 0.0
        row["weight_pct"] = f"{wt:.2f}"
    save_df(pos_p, pd.DataFrame(updated_rows, columns=POS_COLS), POS_COLS)

    ret_pct = round((equity / INITIAL_CAPITAL - 1.0) * 100.0, 2)
    hist_df = load_df(hist_p, HIST_COLS)
    hist_df = hist_df[hist_df["date"] != asof].copy()
    new_h = pd.DataFrame([{
        "date": asof,
        "equity": f"{equity:.2f}",
        "cash": f"{cash:.2f}",
        "market_value": f"{total_mv:.2f}",
        "positions_count": str(len(updated_rows)),
        "return_pct": f"{ret_pct:.2f}",
        "regime": str(meta.get("regime") or "UNKNOWN"),
        "policy_pulse": str((meta.get("last_signals") or {}).get("policy_pulse_score") or 50.0),
    }], columns=HIST_COLS)
    hist_df = pd.concat([hist_df, new_h], ignore_index=True).sort_values("date")
    save_df(hist_p, hist_df, HIST_COLS)

    meta["equity"] = equity
    meta["return_pct"] = ret_pct
    meta["last_mark_date"] = asof
    meta["last_update"] = now_bj_iso()

    # NAV Drift Kill-Switch check with verified ex-dividend cash exemption
    div_data = load_json(root / "dashboard" / "data" / "dividends_cn.json", default={}) or {}
    ex_div_exempt = float(div_data.get("ex_div_cash_exempt_cny") or 0.0)
    prev_eq = float(hist_df.iloc[-2]["equity"]) if len(hist_df) >= 2 else INITIAL_CAPITAL
    eff_eq = equity + ex_div_exempt
    raw_day_chg = ((equity / prev_eq) - 1.0) * 100.0 if prev_eq > 0 else 0.0
    adj_day_chg = ((eff_eq / prev_eq) - 1.0) * 100.0 if prev_eq > 0 else 0.0
    drift_alert = adj_day_chg <= -6.0
    meta["nav_drift_guard"] = {
        "asof": asof,
        "raw_day_pct": round(raw_day_chg, 2),
        "ex_div_cash_exempt_cny": round(ex_div_exempt, 2),
        "effective_day_pct": round(adj_day_chg, 2),
        "kill_switch_triggered": drift_alert,
        "status_zh": "异常漂移熔断预警" if drift_alert else ("除息现金在途已豁免" if ex_div_exempt > 0 else "净值正常"),
    }

    save_json(meta_p, meta)
    print(f"[Mark] {asof} Equity=¥{equity:,.2f} ({ret_pct:+.2f}%), Cash=¥{cash:,.2f}, Pos={len(updated_rows)}")
    return meta


def export_dashboard(root: Path = ROOT) -> dict:
    """Export dashboard/data/a_strategy.json consumed by index.html."""
    meta = init_meta_if_missing(root / "a_ledger_meta.json")
    pos_df = load_df(root / "a_ledger_positions.csv", POS_COLS)
    txn_df = load_df(root / "a_ledger_transactions.csv", TXN_COLS)
    pend_df = load_df(root / "a_ledger_pending_orders.csv", PENDING_COLS)
    hist_df = load_df(root / "a_ledger_history.csv", HIST_COLS)
    reg = load_json(root / "strategy_registry.json", default={})

    sid = str(meta.get("strategy_id") or DEFAULT_STRATEGY_ID)
    arch_item = next((x for x in (reg.get("strategy_archive") or []) if x.get("id") == sid), {})
    sig = meta.get("last_signals") or {}

    def _to_records(df: pd.DataFrame) -> List[dict]:
        recs = []
        for _, r in df.iterrows():
            d = {}
            for k, v in r.items():
                if k in ("shares", "positions_count"):
                    d[k] = int(float(v)) if (v not in ("", None) and not pd.isna(v)) else 0
                elif k in ("entry_price", "peak_close", "stop_price", "last_price", "market_value",
                           "unrealized_pnl", "unrealized_pnl_pct", "weight_pct", "price", "gross_amount",
                           "fee", "realized_pnl", "target_weight", "reference_price", "execution_price",
                           "equity", "cash", "return_pct", "policy_pulse"):
                    try:
                        fv = float(v) if (v not in ("", None) and not pd.isna(v)) else None
                        d[k] = fv if (fv is not None and math.isfinite(fv)) else None
                    except Exception:
                        d[k] = None
                elif k == "is_etf":
                    d[k] = str(v) in ("1", "True", "true")
                else:
                    d[k] = None if pd.isna(v) else v
            recs.append(d)
        return recs

    open_pos = _to_records(pos_df[pos_df["status"].str.upper() == "OPEN"]) if not pos_df.empty else []
    open_pos.sort(key=lambda x: float(x.get("weight_pct") or 0.0), reverse=True)
    txns = _to_records(txn_df.tail(40)) if not txn_df.empty else []
    txns.reverse()
    pends = _to_records(pend_df.tail(40)) if not pend_df.empty else []
    hist = _to_records(hist_df.tail(250)) if not hist_df.empty else []

    prev_dash = load_json(root / "dashboard" / "data" / "a_strategy.json", default={}) or {}
    payload = {
        "schema_version": "cn_strategy.v1",
        "strategy": {
            "id": sid,
            "name": arch_item.get("name") or eng.STRATEGY_META_BY_ID.get(sid, {}).get("name") or sid,
            "architecture": arch_item.get("architecture") or eng.STRATEGY_META_BY_ID.get(sid, {}).get("architecture") or "",
            "effective_date": meta.get("effective_date"),
            "last_signal_at": meta.get("last_signal_date"),
            "backtest_return": arch_item.get("backtest_return"),
            "backtest_sharpe": arch_item.get("backtest_sharpe"),
            "backtest_max_drawdown": arch_item.get("backtest_mdd"),
            "calmar": arch_item.get("calmar"),
            "max_drawdown_target": -0.20,
        },
        "regime": meta.get("regime") or sig.get("regime") or "UNKNOWN",
        "stock_weight_pct": sig.get("stock_weight_pct", 0.0),
        "etf_weight_pct": sig.get("etf_weight_pct", 0.0),
        "cash_weight_pct": sig.get("cash_weight_pct", 100.0),
        "signals": sig,
        "portfolio": {
            "portfolio_id": PORTFOLIO_ID,
            "currency": "CNY",
            "initial_capital": INITIAL_CAPITAL,
            "equity": meta.get("equity", INITIAL_CAPITAL),
            "cash": meta.get("cash", INITIAL_CAPITAL),
            "realized_pnl": meta.get("realized_pnl", 0.0),
            "return_pct": meta.get("return_pct", 0.0),
            "positions_count": len(open_pos),
            "last_trade_date": meta.get("last_trade_date"),
            "last_update": meta.get("last_update"),
            "positions": open_pos,
            "pending_orders": pends,
            "transactions": txns,
            "history": hist,
        },
        "etf_premiums": prev_dash.get("etf_premiums") or [],
        "qdii_best_picks": prev_dash.get("qdii_best_picks") or [],
        "runtime": {
            "generated_at": now_bj_iso(),
            "model_lock": "deepseek-flash (官方 DeepSeek V4.1 · 仅政策与宏观解读)",
        },
    }
    save_json(root / "dashboard" / "data" / "a_strategy.json", payload)
    print(f"[Dashboard] Exported dashboard/data/a_strategy.json ({sid}, {len(open_pos)} positions)")
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description="A-Share Causal T+1 Paper Ledger (CN-500000-001)")
    ap.add_argument("--mode", choices=["scan", "execute", "mark", "dashboard"], required=True)
    ap.add_argument("--force-rebalance", action="store_true")
    ap.add_argument("--intraday-open", action="store_true", help="Allow filling today's eligible orders at real 09:30 Tencent open price")
    args = ap.parse_args()

    if args.mode == "scan":
        run_scan(ROOT, force_rebalance=args.force_rebalance)
    elif args.mode == "execute":
        run_execute(ROOT, allow_intraday_open=args.intraday_open)
    elif args.mode == "mark":
        run_mark(ROOT)
    elif args.mode == "dashboard":
        export_dashboard(ROOT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
