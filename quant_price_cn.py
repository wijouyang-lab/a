#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A-Share OHLCV & Universe Updater (Tushare Pro Primary + Free EastMoney/Yahoo Fallback).

Writes:
  - data/cn_trade_cal.csv          : SSE trading calendar
  - cn_universe.csv                : Liquid A-share stock universe + industry + policy_theme
  - quant_price_history_cn.csv     : Idempotent daily OHLCV + adj_close + amount + pct_chg
                                     for universe stocks + 26 Macro/Haven/Policy Sector ETFs

Design Principles:
  - Uses TUSHARE_TOKEN from environment when available (1 pro.daily(trade_date=...) call fetches
    the entire A-share market for a date — fast and quota-friendly).
  - Automatically falls back to EastMoney public kline API (free, zero API key) when a specific
    Tushare endpoint (e.g. fund_daily or adj_factor) lacks points or TUSHARE_TOKEN is unset.
  - Preserves both raw open/close (for 100-share integer lot paper execution) and adj_close
    (for split/dividend-clean momentum, SMA200, volatility, and covariance).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd

import a_universe as au
import cn_market_calendar as cal

ROOT = Path(__file__).resolve().parent
PRICE_FILE = ROOT / "quant_price_history_cn.csv"
ARCHIVE_10Y_FILE = ROOT / "data" / "cn_history_10y.csv.gz"
UNIVERSE_FILE = ROOT / "cn_universe.csv"
CAL_FILE = ROOT / "data" / "cn_trade_cal.csv"

PRICE_COLS = [
    "date", "ticker", "open", "high", "low", "close",
    "adj_close", "volume", "amount", "pct_chg",
]

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
}


def _init_tushare(free_only: bool = False):
    if free_only:
        return None
    token = (os.environ.get("TUSHARE_TOKEN") or "").strip()
    if not token:
        return None
    try:
        import tushare as ts
        ts.set_token(token)
        return ts.pro_api()
    except Exception as e:
        print(f"[WARN] Tushare init failed ({e}); falling back to free sources.")
        return None


def _http_json(url: str, timeout: int = 12) -> Optional[dict]:
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return None


def _em_secid(ts_code: str) -> str:
    code, mkt = ts_code.upper().split(".")
    prefix = "1" if mkt == "SH" else "0"
    return f"{prefix}.{code}"


def fetch_eastmoney_kline(
    ts_code: str,
    start_date: str,
    end_date: str,
    fqt: int = 0,
    timeout: int = 12,
) -> pd.DataFrame:
    """Fetch daily OHLCV from EastMoney public kline API (fqt=0 raw, fqt=1 qfq, fqt=2 hfq)."""
    beg = start_date.replace("-", "")
    end = end_date.replace("-", "")
    secid = _em_secid(ts_code)
    params = urllib.parse.urlencode({
        "secid": secid,
        "ut": "fa5fd1943c7b386f172d6893dbfba10b",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": "101",
        "fqt": str(fqt),
        "beg": beg,
        "end": end,
    })
    url = f"https://push2his.eastmoney.com/api/qt/stock/kline/get?{params}"
    obj = _http_json(url, timeout=timeout)
    klines = ((obj or {}).get("data") or {}).get("klines") or []
    if not klines:
        return pd.DataFrame(columns=PRICE_COLS)
    rows = []
    for line in klines:
        parts = str(line).split(",")
        if len(parts) < 9:
            continue
        try:
            d = parts[0][:10]
            o, c, h, l = float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4])
            vol = float(parts[5])
            amt = float(parts[6])
            pct = float(parts[8]) if parts[8] not in ("", "-") else np.nan
            if c <= 0:
                continue
            rows.append({
                "date": d,
                "ticker": ts_code.upper(),
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "adj_close": c,
                "volume": vol,
                "amount": amt,
                "pct_chg": pct,
            })
        except Exception:
            continue
    return pd.DataFrame(rows, columns=PRICE_COLS)


def fetch_yahoo_kline(ts_code: str, period_days: int = 450, timeout: int = 12) -> pd.DataFrame:
    """Secondary free fallback via Yahoo Finance chart API."""
    code, mkt = ts_code.upper().split(".")
    ys = f"{code}.SS" if mkt == "SH" else f"{code}.SZ"
    now_ts = int(time.time()) + 300
    p1 = now_ts - period_days * 86400
    params = urllib.parse.urlencode({
        "period1": p1,
        "period2": now_ts,
        "interval": "1d",
        "events": "history",
        "includeAdjustedClose": "true",
    })
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ys)}?{params}"
    obj = _http_json(url, timeout=timeout)
    res_list = ((obj or {}).get("chart") or {}).get("result") or []
    if not res_list:
        return pd.DataFrame(columns=PRICE_COLS)
    res = res_list[0]
    ts_arr = res.get("timestamp") or []
    ind = res.get("indicators") or {}
    q = (ind.get("quote") or [{}])[0]
    adj_arr = ((ind.get("adjclose") or [{}])[0]).get("adjclose") or []
    rows = []
    prev_c = None
    for i, t in enumerate(ts_arr):
        try:
            c = q["close"][i]
            o = q["open"][i]
            h = q["high"][i]
            l = q["low"][i]
            v = q["volume"][i] or 0.0
            ac = adj_arr[i] if i < len(adj_arr) and adj_arr[i] is not None else c
            if c is None or o is None or c <= 0:
                continue
            d = datetime.fromtimestamp(t, tz=cal.BJ_TZ).strftime("%Y-%m-%d")
            pct = ((c / prev_c - 1.0) * 100.0) if (prev_c and prev_c > 0) else 0.0
            prev_c = float(c)
            rows.append({
                "date": d,
                "ticker": ts_code.upper(),
                "open": round(float(o), 4),
                "high": round(float(h), 4),
                "low": round(float(l), 4),
                "close": round(float(c), 4),
                "adj_close": round(float(ac), 4),
                "volume": float(v),
                "amount": float(v) * float(c),
                "pct_chg": round(float(pct), 4),
            })
        except Exception:
            continue
    return pd.DataFrame(rows, columns=PRICE_COLS)


def _tx_symbol(ts_code: str) -> str:
    code, mkt = ts_code.upper().split(".")
    return ("sh" if mkt == "SH" else "sz") + code


def fetch_tencent_kline(ts_code: str, start_date: str, end_date: str, timeout: int = 10) -> pd.DataFrame:
    """Fetch qfq daily OHLCV from Tencent Finance (free, chunked by 2-year windows, up to 10+ years)."""
    sym = _tx_symbol(ts_code)
    s_dt = date.fromisoformat(start_date[:10])
    e_dt = date.fromisoformat(end_date[:10])
    rows = []
    cur = s_dt
    while cur <= e_dt:
        nxt = min(e_dt, cur + timedelta(days=720))
        url = (
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?"
            f"param={sym},day,{cur.isoformat()},{nxt.isoformat()},640,qfq"
        )
        obj = _http_json(url, timeout=timeout)
        node = ((obj or {}).get("data") or {})
        if isinstance(node, dict):
            sub = node.get(sym) or {}
            krows = sub.get("qfqday") or sub.get("day") or []
            for r in krows:
                if not isinstance(r, list) or len(r) < 6:
                    continue
                try:
                    d = str(r[0])[:10]
                    o, c, h, l = float(r[1]), float(r[2]), float(r[3]), float(r[4])
                    vol = float(r[5]) * 100.0  # lots -> shares
                    if c <= 0:
                        continue
                    rows.append({
                        "date": d,
                        "ticker": ts_code.upper(),
                        "open": o, "high": h, "low": l, "close": c,
                        "adj_close": c, "volume": vol, "amount": vol * c, "pct_chg": np.nan,
                    })
                except Exception:
                    continue
        cur = nxt + timedelta(days=1)
    if not rows:
        return pd.DataFrame(columns=PRICE_COLS)
    df = pd.DataFrame(rows, columns=PRICE_COLS).drop_duplicates(subset=["date", "ticker"], keep="last").sort_values("date")
    df["pct_chg"] = (df["adj_close"].pct_change() * 100.0).fillna(0.0).round(4)
    return df


def fetch_akshare_or_baostock_kline(ts_code: str, start_date: str, end_date: str) -> pd.DataFrame:
    """Optional free fallback via akshare or baostock when installed."""
    code = ts_code.split(".")[0]
    try:
        import akshare as ak  # type: ignore
        beg, end = start_date.replace("-", ""), end_date.replace("-", "")
        if au.is_etf(ts_code):
            adf = ak.fund_etf_hist_em(symbol=code, period="daily", start_date=beg, end_date=end, adjust="qfq")
        else:
            adf = ak.stock_zh_a_hist(symbol=code, period="daily", start_date=beg, end_date=end, adjust="qfq")
        if adf is not None and not adf.empty:
            out = pd.DataFrame({
                "date": adf["日期"].astype(str).str.slice(0, 10),
                "ticker": ts_code.upper(),
                "open": pd.to_numeric(adf["开盘"], errors="coerce"),
                "high": pd.to_numeric(adf["最高"], errors="coerce"),
                "low": pd.to_numeric(adf["最低"], errors="coerce"),
                "close": pd.to_numeric(adf["收盘"], errors="coerce"),
                "adj_close": pd.to_numeric(adf["收盘"], errors="coerce"),
                "volume": pd.to_numeric(adf["成交量"], errors="coerce") * 100.0,
                "amount": pd.to_numeric(adf["成交额"], errors="coerce"),
                "pct_chg": pd.to_numeric(adf.get("涨跌幅"), errors="coerce"),
            })
            return out[PRICE_COLS].dropna(subset=["close"])
    except Exception:
        pass
    try:
        import baostock as bs  # type: ignore
        bs_code = ("sh." if ts_code.endswith(".SH") else "sz.") + code
        rs = bs.query_history_k_data_plus(
            bs_code, "date,open,high,low,close,volume,amount,pctChg",
            start_date=start_date, end_date=end_date, frequency="d", adjustflag="2",
        )
        brows = []
        while rs.error_code == "0" and rs.next():
            brows.append(rs.get_row_data())
        if brows:
            bdf = pd.DataFrame(brows, columns=["date", "open", "high", "low", "close", "volume", "amount", "pct_chg"])
            for col in ("open", "high", "low", "close", "volume", "amount", "pct_chg"):
                bdf[col] = pd.to_numeric(bdf[col], errors="coerce")
            bdf["ticker"] = ts_code.upper()
            bdf["adj_close"] = bdf["close"]
            return bdf[PRICE_COLS].dropna(subset=["close"])
    except Exception:
        pass
    return pd.DataFrame(columns=PRICE_COLS)


_EM_FAIL_COUNT = 0


def fetch_free_kline(ts_code: str, start_date: str, end_date: str) -> pd.DataFrame:
    """Multi-source free fallback: Tencent fqkline qfq (1st — clean China splits!) -> EastMoney -> Yahoo -> AkShare/BaoStock."""
    global _EM_FAIL_COUNT
    span_days = max(1, (date.fromisoformat(end_date) - date.fromisoformat(start_date)).days)
    min_rows = 15 if span_days > 60 else 1
    # 1. Tencent Finance chunked qfq kline (clean official SSE/SZSE forward-adjusted prices, works on GitHub Actions!)
    tx_df = fetch_tencent_kline(ts_code, start_date, end_date, timeout=10)
    if not tx_df.empty and len(tx_df) >= min_rows:
        return tx_df
    # 2. EastMoney (with circuit breaker)
    if _EM_FAIL_COUNT < 3:
        raw = fetch_eastmoney_kline(ts_code, start_date, end_date, fqt=0, timeout=6)
        if not raw.empty:
            _EM_FAIL_COUNT = 0
            qfq = fetch_eastmoney_kline(ts_code, start_date, end_date, fqt=1, timeout=6)
            if not qfq.empty:
                adj_map = dict(zip(qfq["date"], qfq["close"]))
                raw["adj_close"] = raw["date"].map(adj_map).fillna(raw["close"])
            return raw
        _EM_FAIL_COUNT += 1
    # 3. Yahoo Finance last resort
    days = max(30, (date.fromisoformat(end_date) - date.fromisoformat(start_date)).days + 30)
    yf_df = fetch_yahoo_kline(ts_code, period_days=days, timeout=10)
    if not yf_df.empty:
        yf_df = yf_df[(yf_df["date"] >= start_date) & (yf_df["date"] <= end_date)]
        if len(yf_df) >= 15:
            return yf_df
    # 4. Optional AkShare / BaoStock if installed
    return fetch_akshare_or_baostock_kline(ts_code, start_date, end_date)


def refresh_calendar(pro, start_date: str, end_date: str) -> List[str]:
    if pro is not None:
        try:
            df = pro.trade_cal(
                exchange="SSE",
                start_date=start_date.replace("-", ""),
                end_date=end_date.replace("-", ""),
                is_open="1",
            )
            if df is not None and not df.empty:
                dates = [f"{d[:4]}-{d[4:6]}-{d[6:8]}" for d in df["cal_date"].astype(str)]
                cal.save_open_dates(dates, CAL_FILE)
                return sorted(dates)
        except Exception as e:
            print(f"[WARN] Tushare trade_cal failed ({e}); using fallback calendar.")
    return cal.trading_days_between(start_date, end_date, CAL_FILE)


def refresh_universe(pro, target_size: int = 200) -> pd.DataFrame:
    """Build or refresh cn_universe.csv with liquid non-ST A-share stocks + policy themes."""
    seed_rows = [
        {
            "ts_code": code,
            "name": name,
            "industry": ind,
            "policy_theme": au.map_industry_to_policy_theme(ind),
        }
        for code, name, ind in au.SEED_ASHARE_STOCKS
    ]
    existing_map: Dict[str, dict] = {r["ts_code"]: r for r in seed_rows}

    if UNIVERSE_FILE.exists():
        try:
            old_df = pd.read_csv(UNIVERSE_FILE)
            for _, r in old_df.iterrows():
                c = str(r.get("ts_code") or "").strip().upper()
                if c and c not in existing_map:
                    ind = str(r.get("industry") or "")
                    existing_map[c] = {
                        "ts_code": c,
                        "name": str(r.get("name") or c),
                        "industry": ind,
                        "policy_theme": str(r.get("policy_theme") or au.map_industry_to_policy_theme(ind)),
                    }
        except Exception:
            pass

    if pro is not None:
        try:
            basic = pro.stock_basic(
                exchange="",
                list_status="L",
                fields="ts_code,name,industry,list_date,market",
            )
            if basic is not None and not basic.empty:
                # Filter out ST / *ST / Beijing Exchange / newly listed (<120 days)
                cutoff = (date.today() - timedelta(days=120)).strftime("%Y%m%d")
                basic = basic[
                    ~basic["name"].astype(str).str.contains("ST|退", case=False, na=False)
                    & basic["ts_code"].astype(str).str.endswith((".SH", ".SZ"))
                    & (basic["list_date"].astype(str) <= cutoff)
                ].copy()
                basic_map = basic.set_index("ts_code").to_dict("index")

                # Update metadata for seed stocks
                for c in list(existing_map.keys()):
                    if c in basic_map:
                        ind = str(basic_map[c].get("industry") or existing_map[c]["industry"])
                        existing_map[c] = {
                            "ts_code": c,
                            "name": str(basic_map[c].get("name") or existing_map[c]["name"]),
                            "industry": ind,
                            "policy_theme": au.map_industry_to_policy_theme(ind),
                        }

                # Try CSI 300 constituents first; if unavailable, rank by recent daily amount
                added = 0
                try:
                    end_d = date.today().strftime("%Y%m%d")
                    beg_d = (date.today() - timedelta(days=45)).strftime("%Y%m%d")
                    iw = pro.index_weight(index_code="000300.SH", start_date=beg_d, end_date=end_d)
                    if iw is not None and not iw.empty:
                        latest_td = iw["trade_date"].max()
                        top_iw = iw[iw["trade_date"] == latest_td].sort_values("weight", ascending=False)
                        for code in top_iw["con_code"].astype(str).head(target_size):
                            if code in basic_map and code not in existing_map:
                                ind = str(basic_map[code].get("industry") or "")
                                existing_map[code] = {
                                    "ts_code": code,
                                    "name": str(basic_map[code].get("name") or code),
                                    "industry": ind,
                                    "policy_theme": au.map_industry_to_policy_theme(ind),
                                }
                                added += 1
                except Exception:
                    pass

                if added == 0:
                    # Fallback: pick top liquid stocks from latest trading day via pro.daily
                    recent_days = cal.trading_days_between(
                        (date.today() - timedelta(days=14)).isoformat(),
                        date.today().isoformat(),
                        CAL_FILE,
                    )
                    for td in reversed(recent_days):
                        try:
                            ddf = pro.daily(trade_date=td.replace("-", ""))
                            if ddf is not None and not ddf.empty:
                                ddf = ddf[ddf["ts_code"].isin(basic_map)].sort_values("amount", ascending=False)
                                for code in ddf["ts_code"].astype(str).head(target_size):
                                    if code not in existing_map:
                                        ind = str(basic_map[code].get("industry") or "")
                                        existing_map[code] = {
                                            "ts_code": code,
                                            "name": str(basic_map[code].get("name") or code),
                                            "industry": ind,
                                            "policy_theme": au.map_industry_to_policy_theme(ind),
                                        }
                                break
                        except Exception:
                            continue
        except Exception as e:
            print(f"[WARN] Tushare universe refresh failed ({e}); keeping existing/seed universe.")

    udf = pd.DataFrame(list(existing_map.values())).sort_values("ts_code").reset_index(drop=True)
    udf.to_csv(UNIVERSE_FILE, index=False, encoding="utf-8-sig")
    print(f"[Universe] {len(udf)} A-share stocks saved to {UNIVERSE_FILE.name}")
    return udf


def load_existing_prices(path: Path = PRICE_FILE) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=PRICE_COLS)
    try:
        df = pd.read_csv(path, dtype={"date": str, "ticker": str})
        for col in PRICE_COLS:
            if col not in df.columns:
                df[col] = np.nan
        return df[PRICE_COLS]
    except Exception:
        return pd.DataFrame(columns=PRICE_COLS)


def update_prices_tushare(
    pro,
    stock_codes: Set[str],
    etf_codes: List[str],
    target_dates: List[str],
    existing_df: pd.DataFrame,
) -> pd.DataFrame:
    """Pull missing dates via Tushare pro.daily + adj_factor + fund_daily (with free ETF fallback)."""
    existing_stock_dates: Set[str] = set()
    if not existing_df.empty:
        stk_mask = existing_df["ticker"].isin(stock_codes)
        counts = existing_df.loc[stk_mask].groupby("date")["ticker"].nunique()
        min_cov = max(20, int(len(stock_codes) * 0.50))
        existing_stock_dates = set(counts[counts >= min_cov].index.astype(str))

    missing_dates = [d for d in target_dates if d not in existing_stock_dates]
    new_frames: List[pd.DataFrame] = []

    print(f"[Tushare] Stock universe={len(stock_codes)}, target_dates={len(target_dates)}, missing_dates={len(missing_dates)}")
    for idx, d in enumerate(missing_dates):
        td = d.replace("-", "")
        try:
            ddf = pro.daily(
                trade_date=td,
                fields="ts_code,trade_date,open,high,low,close,vol,amount,pct_chg",
            )
            if ddf is None or ddf.empty:
                continue
            ddf = ddf[ddf["ts_code"].isin(stock_codes)].copy()
            if ddf.empty:
                continue
            adj_map: Dict[str, float] = {}
            try:
                adf = pro.adj_factor(trade_date=td, fields="ts_code,adj_factor")
                if adf is not None and not adf.empty:
                    adj_map = dict(zip(adf["ts_code"], pd.to_numeric(adf["adj_factor"], errors="coerce")))
            except Exception:
                pass
            out = pd.DataFrame({
                "date": d,
                "ticker": ddf["ts_code"].astype(str),
                "open": pd.to_numeric(ddf["open"], errors="coerce"),
                "high": pd.to_numeric(ddf["high"], errors="coerce"),
                "low": pd.to_numeric(ddf["low"], errors="coerce"),
                "close": pd.to_numeric(ddf["close"], errors="coerce"),
                "adj_close": pd.to_numeric(ddf["close"], errors="coerce"),
                "volume": pd.to_numeric(ddf["vol"], errors="coerce") * 100.0,      # Tushare vol is in lots (手)
                "amount": pd.to_numeric(ddf["amount"], errors="coerce") * 1000.0,  # Tushare amount is in 千元
                "pct_chg": pd.to_numeric(ddf["pct_chg"], errors="coerce"),
            })
            if adj_map:
                factors = out["ticker"].map(adj_map).astype(float)
                out["adj_close"] = np.where(factors.notna() & (factors > 0), out["close"] * factors, out["close"])
            new_frames.append(out[PRICE_COLS])
            if (idx + 1) % 30 == 0:
                print(f"  ... fetched {idx + 1}/{len(missing_dates)} stock sessions")
            time.sleep(0.18)  # gentle Tushare rate limit guard
        except Exception as e:
            print(f"[WARN] Tushare daily {d} failed: {e}")
            time.sleep(0.5)

    # ETFs: try Tushare fund_daily per ETF (only for missing range), fallback to EastMoney/Yahoo
    start_str = target_dates[0] if target_dates else (date.today() - timedelta(days=400)).isoformat()
    end_str = target_dates[-1] if target_dates else date.today().isoformat()
    for etf in etf_codes:
        etf_existing = existing_df[existing_df["ticker"] == etf] if not existing_df.empty else pd.DataFrame()
        etf_max = str(etf_existing["date"].max()) if not etf_existing.empty else ""
        etf_beg = start_str if (not etf_max or len(etf_existing) < 200) else (
            date.fromisoformat(etf_max) - timedelta(days=5)
        ).isoformat()
        if etf_max >= end_str and len(etf_existing) >= 200:
            continue
        fetched = pd.DataFrame(columns=PRICE_COLS)
        try:
            fdf = pro.fund_daily(
                ts_code=etf,
                start_date=etf_beg.replace("-", ""),
                end_date=end_str.replace("-", ""),
            )
            if fdf is not None and not fdf.empty:
                fdf = fdf.sort_values("trade_date")
                dates_iso = fdf["trade_date"].astype(str).apply(lambda s: f"{s[:4]}-{s[4:6]}-{s[6:8]}")
                adj_s = None
                try:
                    fa = pro.fund_adj(ts_code=etf, start_date=etf_beg.replace("-", ""), end_date=end_str.replace("-", ""))
                    if fa is not None and not fa.empty:
                        fmap = dict(zip(fa["trade_date"].astype(str), pd.to_numeric(fa["adj_factor"], errors="coerce")))
                        adj_s = fdf["trade_date"].astype(str).map(fmap)
                except Exception:
                    pass
                closes = pd.to_numeric(fdf["close"], errors="coerce")
                adj_c = closes * adj_s if (adj_s is not None and adj_s.notna().any()) else closes
                fetched = pd.DataFrame({
                    "date": dates_iso,
                    "ticker": etf,
                    "open": pd.to_numeric(fdf["open"], errors="coerce"),
                    "high": pd.to_numeric(fdf["high"], errors="coerce"),
                    "low": pd.to_numeric(fdf["low"], errors="coerce"),
                    "close": closes,
                    "adj_close": adj_c.fillna(closes),
                    "volume": pd.to_numeric(fdf["vol"], errors="coerce") * 100.0,
                    "amount": pd.to_numeric(fdf["amount"], errors="coerce") * 1000.0,
                    "pct_chg": pd.to_numeric(fdf["pct_chg"], errors="coerce"),
                })[PRICE_COLS]
                time.sleep(0.15)
        except Exception as e:
            print(f"[INFO] Tushare fund_daily {etf} unavailable ({e}); using free fallback.")
        if fetched.empty or str(fetched["date"].max()) < end_str:
            fb = fetch_free_kline(etf, etf_beg, end_str)
            if not fb.empty:
                fetched = pd.concat([fetched, fb], ignore_index=True).drop_duplicates(subset=["date", "ticker"], keep="last")
            time.sleep(0.08)
        if not fetched.empty:
            new_frames.append(fetched)

    return _merge_and_normalize(existing_df, new_frames)


def update_prices_free(
    tickers: List[str],
    start_date: str,
    end_date: str,
    existing_df: pd.DataFrame,
) -> pd.DataFrame:
    """Free EastMoney + Yahoo kline updater (zero API key required, concurrent)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    new_frames: List[pd.DataFrame] = []
    todo: List[Tuple[str, str]] = []
    for tk in tickers:
        ex = existing_df[existing_df["ticker"] == tk] if not existing_df.empty else pd.DataFrame()
        ex_max = str(ex["date"].max()) if not ex.empty else ""
        beg = start_date if (not ex_max or len(ex) < 180) else (
            date.fromisoformat(ex_max) - timedelta(days=5)
        ).isoformat()
        if ex_max >= end_date and len(ex) >= 180:
            continue
        todo.append((tk, beg))

    print(f"[Free Source] Updating {len(todo)}/{len(tickers)} A-share tickers ({start_date}..{end_date})")
    # Probe first 3 sequentially so EastMoney circuit-breaker trips cleanly if blocked
    for tk, beg in todo[:3]:
        df = fetch_free_kline(tk, beg, end_date)
        if not df.empty:
            new_frames.append(df)
    rest = todo[3:]
    if rest:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(fetch_free_kline, tk, beg, end_date): tk for tk, beg in rest}
            done = 3
            for fut in as_completed(futs):
                done += 1
                try:
                    df = fut.result()
                    if not df.empty:
                        new_frames.append(df)
                except Exception:
                    pass
                if done % 25 == 0 or done == len(todo):
                    print(f"  ... fetched {done}/{len(todo)} tickers")
    return _merge_and_normalize(existing_df, new_frames)


def _merge_and_normalize(existing_df: pd.DataFrame, new_frames: List[pd.DataFrame]) -> pd.DataFrame:
    frames = [df for df in [existing_df] + new_frames if df is not None and not df.empty]
    if not frames:
        return pd.DataFrame(columns=PRICE_COLS)
    merged = pd.concat(frames, ignore_index=True)
    merged["date"] = merged["date"].astype(str).str.slice(0, 10)
    merged["ticker"] = merged["ticker"].astype(str).str.upper().str.strip()
    for col in ("open", "high", "low", "close", "adj_close", "volume", "amount", "pct_chg"):
        merged[col] = pd.to_numeric(merged[col], errors="coerce")
    merged = merged.dropna(subset=["date", "ticker", "close"])
    merged = merged[merged["close"] > 0]
    merged = merged.drop_duplicates(subset=["date", "ticker"], keep="last")
    merged = merged.sort_values(["ticker", "date"]).reset_index(drop=True)

    # Normalize adj_close to match latest close scale per ticker (clean qfq scale) while preserving exact returns
    # Also backfill missing pct_chg from adj_close (pandas 2.x & 3.x safe)
    norm_parts: List[pd.DataFrame] = []
    for tk, g in merged.groupby("ticker", sort=False):
        g = g.copy()
        ac = g["adj_close"].copy()
        if ac.isna().all():
            ac = g["close"].copy()
        else:
            ac = ac.ffill().bfill().fillna(g["close"])
        last_ac = float(ac.iloc[-1])
        last_c = float(g["close"].iloc[-1])
        if last_ac > 0 and last_c > 0 and abs(last_ac / last_c - 1.0) > 1e-4:
            ac = ac * (last_c / last_ac)
        g["adj_close"] = ac.round(4)
        calc_pct = g["adj_close"].pct_change() * 100.0
        g["pct_chg"] = g["pct_chg"].fillna(calc_pct).fillna(0.0).round(4)
        g["ticker"] = tk
        norm_parts.append(g)
    merged = pd.concat(norm_parts, ignore_index=True) if norm_parts else merged
    merged = merged.sort_values(["date", "ticker"]).reset_index(drop=True)
    return merged[PRICE_COLS]


def main() -> int:
    ap = argparse.ArgumentParser(description="A-Share OHLCV Updater (Tushare primary + free fallback)")
    ap.add_argument("--backfill-days", type=int, default=460, help="Lookback calendar days on initial bootstrap")
    ap.add_argument("--incremental-days", type=int, default=14, help="Lookback calendar days for daily update")
    ap.add_argument("--universe-size", type=int, default=180, help="Target A-share stock universe count")
    ap.add_argument("--free-only", action="store_true", help="Force free Yahoo/Tencent/EastMoney sources (skip Tushare)")
    ap.add_argument("--build-10y-archive", action="store_true", help="Build compressed 10Y historical archive (data/cn_history_10y.csv.gz) for multi-cycle backtesting")
    args = ap.parse_args()

    pro = _init_tushare(free_only=args.free_only)
    today_bj = cal.now_bj().date()
    end_str = today_bj.isoformat()

    if args.build_10y_archive:
        start_10y = (today_bj - timedelta(days=3660)).isoformat()
        udf = refresh_universe(pro, target_size=args.universe_size)
        all_tickers = [e.ts_code for e in au.ETF_SPECS] + sorted(set(udf["ts_code"].astype(str).str.upper()))
        df_10y = update_prices_free(all_tickers, start_10y, end_str, pd.DataFrame(columns=PRICE_COLS))
        if not df_10y.empty:
            ARCHIVE_10Y_FILE.parent.mkdir(parents=True, exist_ok=True)
            df_10y.to_csv(ARCHIVE_10Y_FILE, index=False, compression="gzip", encoding="utf-8")
            print(
                f"[OK] Saved 10Y archive: {len(df_10y):,} rows ({df_10y['ticker'].nunique()} tickers, "
                f"{df_10y['date'].nunique()} sessions, {df_10y['date'].min()}..{df_10y['date'].max()}) -> {ARCHIVE_10Y_FILE}"
            )
        return 0

    existing_df = load_existing_prices(PRICE_FILE)
    is_bootstrap = existing_df.empty or existing_df["date"].nunique() < 220
    lookback = args.backfill_days if is_bootstrap else args.incremental_days
    start_str = (today_bj - timedelta(days=lookback)).isoformat()

    cal_start = (today_bj - timedelta(days=max(args.backfill_days, 500))).isoformat()
    cal_end = (today_bj + timedelta(days=60)).isoformat()
    open_dates = refresh_calendar(pro, cal_start, cal_end)
    target_dates = [d for d in open_dates if start_str <= d <= end_str]

    udf = refresh_universe(pro, target_size=args.universe_size)
    stock_codes = set(udf["ts_code"].astype(str).str.upper())
    etf_codes = [e.ts_code for e in au.ETF_SPECS]

    if pro is not None:
        updated = update_prices_tushare(pro, stock_codes, etf_codes, target_dates, existing_df)
    else:
        all_tickers = etf_codes + sorted(stock_codes)
        updated = update_prices_free(all_tickers, start_str, end_str, existing_df)

    # Keep rolling 3.5 years max so CSV remains compact (<25MB) for GitHub
    cutoff_keep = (today_bj - timedelta(days=1300)).isoformat()
    if not updated.empty:
        updated = updated[updated["date"] >= cutoff_keep].reset_index(drop=True)
        updated.to_csv(PRICE_FILE, index=False, encoding="utf-8")
        print(
            f"[OK] Saved {len(updated):,} rows ({updated['ticker'].nunique()} tickers, "
            f"{updated['date'].nunique()} sessions, {updated['date'].min()}..{updated['date'].max()}) -> {PRICE_FILE.name}"
        )
    else:
        print("[WARN] No price rows available; existing file preserved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
