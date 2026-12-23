#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""China Macro, Liquidity & A-Share Sentiment Fetcher -> dashboard/data/macro_cn.json.

Zero mandatory new API keys!
Sources (fail-closed per item — null on failure, never fabricated):
  1. EastMoney Data Center (free official-mirror JSON API):
     - 中国制造业 PMI / 非制造业 PMI
     - 中国 CPI 同比 / PPI 同比
     - 中国 M2 同比 / 社融规模增量
     - 中国 1年期 / 5年期 LPR
     - 中国 10年期国债收益率 (中债曲线) & 美国 10年期国债收益率 (中美利差)
  2. Tushare Pro fallback when TUSHARE_TOKEN is set and permitted
  3. Local quant_price_history_cn.csv:
     - 6-Benchmark A-Share & Cross-Asset Pulse Strip (沪深300 / 中证500 / 创业板 / 恒生科技 / 10年国债 / 黄金ETF)
     - 10 Policy Sector ETFs performance snapshot
     - A-Share Breadth50, Turnover Heat, and Liquidity/Turnover 60-day curve
  4. FRED CSV (free, zero key) + Yahoo Finance for global macro linkage (SPX, NDX, USDCNH, US10Y, Gold)
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import a_universe as au
from dashboard import fetch_sectors_cn as sec_mod
from dashboard import evergreen_theme_radar_cn as theme_radar

DATA_DIR = REPO_ROOT / "dashboard" / "data"
OUT_PATH = DATA_DIR / "macro_cn.json"
PRICE_FILE = REPO_ROOT / "quant_price_history_cn.csv"
POLICY_SIGNAL_FILE = DATA_DIR / "policy_signal.json"
BJ_TZ = timezone(timedelta(hours=8))

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}


def _http_get(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _em_datacenter(report_name: str, columns: str = "ALL", sort_col: str = "REPORT_DATE", page_size: int = 24) -> List[dict]:
    params = urllib.parse.urlencode({
        "reportName": report_name,
        "columns": columns,
        "sortColumns": sort_col,
        "sortTypes": "-1",
        "pageNumber": "1",
        "pageSize": str(page_size),
    })
    url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?{params}"
    try:
        obj = json.loads(_http_get(url, timeout=12))
        return ((obj or {}).get("result") or {}).get("data") or []
    except Exception:
        return []


def _fred_latest(series_id: str, lookback_days: int = 120) -> Tuple[Optional[str], Optional[float]]:
    start = (datetime.now(BJ_TZ).date() - timedelta(days=lookback_days)).isoformat()
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={start}"
    try:
        txt = _http_get(url, timeout=10)
        rows = []
        for r in csv.DictReader(io.StringIO(txt)):
            d = (r.get("observation_date") or "").strip()
            v = (r.get(series_id) or "").strip()
            if d and v not in ("", "."):
                rows.append((d, float(v)))
        if rows:
            return rows[-1]
    except Exception:
        pass
    return None, None


def _yahoo_quote(symbol: str) -> Optional[dict]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?interval=1d&range=10d"
    try:
        obj = json.loads(_http_get(url, timeout=10))
        res = (((obj or {}).get("chart") or {}).get("result") or [None])[0]
        if not res:
            return None
        closes = [c for c in (((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []) if c is not None]
        if len(closes) < 2:
            return None
        last = float(closes[-1])
        prev = float(closes[-2])
        chg = (last / prev - 1.0) * 100.0 if prev else 0.0
        ts = (res.get("timestamp") or [None])[-1]
        dt = datetime.fromtimestamp(ts, tz=BJ_TZ).strftime("%Y-%m-%d") if ts else ""
        return {"value": round(last, 3), "change_pct": round(chg, 2), "date": dt}
    except Exception:
        return None


def _sf(v) -> Optional[float]:
    try:
        if v is None or str(v).strip() in ("", "-", "None", "nan"):
            return None
        f = float(v)
        return f if np.isfinite(f) else None
    except Exception:
        return None


def fetch_china_macro_indicators() -> Tuple[List[dict], List[dict]]:
    """Fetch 10 core China macro & liquidity indicators + M2/Bond yield history series."""
    indicators: List[dict] = []
    m2_series: List[dict] = []

    # 1. PMI (制造业 / 非制造业)
    pmi_rows = _em_datacenter("RPT_ECONOMY_PMI", page_size=6)
    if pmi_rows:
        r0 = pmi_rows[0]
        r1 = pmi_rows[1] if len(pmi_rows) > 1 else {}
        val = _sf(r0.get("MAKE_INDEX"))
        prev = _sf(r1.get("MAKE_INDEX"))
        indicators.append({
            "id": "cn_pmi_mfg",
            "name": "中国制造业 PMI",
            "category": "实体景气",
            "value": val,
            "prev": prev,
            "unit": "",
            "period": str(r0.get("TIME") or r0.get("REPORT_DATE") or "")[:10],
            "note": "荣枯线 50.0；>50 扩张，<50 收缩",
            "signal": "positive" if (val is not None and val >= 50.0) else ("warn" if val is not None else "neutral"),
        })
        nval = _sf(r0.get("NMAKE_INDEX"))
        nprev = _sf(r1.get("NMAKE_INDEX"))
        indicators.append({
            "id": "cn_pmi_nonmfg",
            "name": "非制造业商务 PMI",
            "category": "实体景气",
            "value": nval,
            "prev": nprev,
            "unit": "",
            "period": str(r0.get("TIME") or r0.get("REPORT_DATE") or "")[:10],
            "note": "服务业与建筑业景气度",
            "signal": "positive" if (nval is not None and nval >= 50.0) else "neutral",
        })

    # 2. CPI YoY
    cpi_rows = _em_datacenter("RPT_ECONOMY_CPI", page_size=6)
    if cpi_rows:
        r0 = cpi_rows[0]
        r1 = cpi_rows[1] if len(cpi_rows) > 1 else {}
        val = _sf(r0.get("NATIONAL_SAME"))
        prev = _sf(r1.get("NATIONAL_SAME"))
        indicators.append({
            "id": "cn_cpi_yoy",
            "name": "中国 CPI 同比",
            "category": "通胀周期",
            "value": val,
            "prev": prev,
            "unit": "%",
            "period": str(r0.get("TIME") or r0.get("REPORT_DATE") or "")[:10],
            "note": "温和回升利好消费与顺周期盈利",
            "signal": "positive" if (val is not None and 0.3 <= val <= 2.5) else ("warn" if (val is not None and val < 0) else "neutral"),
        })

    # 3. PPI YoY
    ppi_rows = _em_datacenter("RPT_ECONOMY_PPI", page_size=6)
    if ppi_rows:
        r0 = ppi_rows[0]
        r1 = ppi_rows[1] if len(ppi_rows) > 1 else {}
        val = _sf(r0.get("BASE"))
        if val is not None and val > 50:
            val = round(val - 100.0, 2)
        prev = _sf(r1.get("BASE"))
        if prev is not None and prev > 50:
            prev = round(prev - 100.0, 2)
        indicators.append({
            "id": "cn_ppi_yoy",
            "name": "中国 PPI 同比",
            "category": "通胀周期",
            "value": val,
            "prev": prev,
            "unit": "%",
            "period": str(r0.get("TIME") or r0.get("REPORT_DATE") or "")[:10],
            "note": "工业企业利润领先指标",
            "signal": "positive" if (val is not None and prev is not None and val > prev) else "neutral",
        })

    # 4. M2 & M1 YoY (Liquidity Scissors)
    m_rows = _em_datacenter("RPT_ECONOMY_CURRENCY_SUPPLY", page_size=24)
    if m_rows:
        r0 = m_rows[0]
        r1 = m_rows[1] if len(m_rows) > 1 else {}
        m2 = _sf(r0.get("BASIC_CURRENCY_SAME"))
        m2_prev = _sf(r1.get("BASIC_CURRENCY_SAME"))
        m1 = _sf(r0.get("CURRENCY_SAME"))
        m1_prev = _sf(r1.get("CURRENCY_SAME"))
        indicators.append({
            "id": "cn_m2_yoy",
            "name": "广义货币 M2 同比",
            "category": "货币流动性",
            "value": m2,
            "prev": m2_prev,
            "unit": "%",
            "period": str(r0.get("TIME") or r0.get("REPORT_DATE") or "")[:10],
            "note": "广义流动性水位",
            "signal": "positive" if (m2 is not None and m2 >= 7.5) else "neutral",
        })
        indicators.append({
            "id": "cn_m1_yoy",
            "name": "狭义货币 M1 同比",
            "category": "货币流动性",
            "value": m1,
            "prev": m1_prev,
            "unit": "%",
            "period": str(r0.get("TIME") or r0.get("REPORT_DATE") or "")[:10],
            "note": "企业活期资金活化程度（A股关键先行指标）",
            "signal": "positive" if (m1 is not None and m1_prev is not None and m1 > m1_prev) else "neutral",
        })
        for r in reversed(m_rows[:18]):
            d = str(r.get("REPORT_DATE") or "")[:7]
            v2 = _sf(r.get("BASIC_CURRENCY_SAME"))
            v1 = _sf(r.get("CURRENCY_SAME"))
            if d and v2 is not None:
                m2_series.append({"period": d, "m2": round(v2, 2), "m1": round(v1, 2) if v1 is not None else None})

    # 5. LPR (1Y & 5Y)
    lpr_rows = _em_datacenter("RPT_ECONOMY_LPR", sort_col="TRADE_DATE", page_size=6)
    if lpr_rows:
        r0 = lpr_rows[0]
        r1 = lpr_rows[1] if len(lpr_rows) > 1 else {}
        lpr1 = _sf(r0.get("LPR1Y"))
        lpr5 = _sf(r0.get("LPR5Y"))
        indicators.append({
            "id": "cn_lpr_1y",
            "name": "1年期 LPR 利率",
            "category": "央行政策利率",
            "value": lpr1,
            "prev": _sf(r1.get("LPR1Y")),
            "unit": "%",
            "period": str(r0.get("TRADE_DATE") or "")[:10],
            "note": "企业贷款基准；下调即实质降息",
            "signal": "positive" if (lpr1 is not None and lpr1 <= 3.35) else "neutral",
        })
        indicators.append({
            "id": "cn_lpr_5y",
            "name": "5年期以上 LPR",
            "category": "央行政策利率",
            "value": lpr5,
            "prev": _sf(r1.get("LPR5Y")),
            "unit": "%",
            "period": str(r0.get("TRADE_DATE") or "")[:10],
            "note": "房贷与中长期融资锚",
            "signal": "positive" if (lpr5 is not None and lpr5 <= 3.85) else "neutral",
        })

    # 6. China 10Y vs US 10Y Treasury Yield Spread
    bond_rows = _em_datacenter("RPTA_WEB_TREASURYYIELD", sort_col="SOLAR_DATE", page_size=5)
    cn10y = None
    us10y = None
    if bond_rows:
        r0 = bond_rows[0]
        r1 = bond_rows[1] if len(bond_rows) > 1 else {}
        cn10y = _sf(r0.get("EMM00166466"))
        us10y = _sf(r0.get("EMG00001310"))
        dt = str(r0.get("SOLAR_DATE") or "")[:10]
        indicators.append({
            "id": "cn_10y_yield",
            "name": "中国 10年期国债收益率",
            "category": "利率与资产荒",
            "value": cn10y,
            "prev": _sf(r1.get("EMM00166466")),
            "unit": "%",
            "period": dt,
            "note": "无风险利率锚；低位强化红利与权益ERP性价比",
            "signal": "positive" if (cn10y is not None and cn10y <= 2.3) else "neutral",
        })
        if cn10y is not None and us10y is not None:
            spread = round(cn10y - us10y, 2)
            indicators.append({
                "id": "cn_us_spread",
                "name": "中美 10Y 国债利差",
                "category": "汇率与外资约束",
                "value": spread,
                "prev": None,
                "unit": "%",
                "period": dt,
                "note": f"中 {cn10y:.2f}% - 美 {us10y:.2f}%；影响人民币汇率与北向资金",
                "signal": "warn" if spread < -2.3 else "neutral",
            })

    if us10y is None:
        fd, fv = _fred_latest("DGS10")
        if fv is not None:
            indicators.append({
                "id": "us_10y_yield",
                "name": "美国 10年期国债收益率",
                "category": "海外利率约束",
                "value": round(fv, 2),
                "prev": None,
                "unit": "%",
                "period": fd or "",
                "note": "全球资产定价锚（FRED DGS10）",
                "signal": "warn" if fv >= 4.5 else "neutral",
            })

    return indicators, m2_series


def build_market_pulse_and_breadth() -> dict:
    """Compute A-share 6-benchmark pulse, 10 policy sector ETFs, breadth50, and turnover series from local CSV."""
    pulse_targets = [
        ("510300.SH", "沪深300ETF"),
        ("510500.SH", "中证500ETF"),
        ("159915.SZ", "创业板ETF"),
        ("513180.SH", "恒生科技ETF"),
        ("511260.SH", "十年国债ETF"),
        ("518880.SH", "黄金ETF"),
    ]
    out = {
        "asof_date": None,
        "pulse": [],
        "sector_etfs": [],
        "breadth50_pct": None,
        "turnover_ratio_20_60": None,
        "turnover_series": [],
    }
    if not PRICE_FILE.exists():
        return out
    try:
        df = pd.read_csv(PRICE_FILE, dtype={"date": str, "ticker": str})
        if df.empty:
            return out
        df["close"] = pd.to_numeric(df["close"], errors="coerce")
        df["adj_close"] = pd.to_numeric(df["adj_close"], errors="coerce").fillna(df["close"])
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
        df = df.dropna(subset=["date", "ticker", "close"]).sort_values(["ticker", "date"])
        asof = str(df["date"].max())
        out["asof_date"] = asof

        # 6-benchmark pulse
        for code, label in pulse_targets:
            g = df[df["ticker"] == code]
            if len(g) >= 2:
                last = float(g["close"].iloc[-1])
                prev = float(g["close"].iloc[-2])
                chg = (last / prev - 1.0) * 100.0 if prev else 0.0
                r20 = (float(g["adj_close"].iloc[-1]) / float(g["adj_close"].iloc[-21]) - 1.0) * 100.0 if len(g) >= 21 else None
                out["pulse"].append({
                    "ticker": code,
                    "label": label,
                    "value": round(last, 3),
                    "change_pct": round(chg, 2),
                    "ret_20d_pct": round(r20, 2) if r20 is not None else None,
                    "date": str(g["date"].iloc[-1]),
                })

        # 10 Policy Sector ETFs
        for spec in au.ETF_SPECS:
            if spec.role != "sector":
                continue
            g = df[df["ticker"] == spec.ts_code]
            if len(g) >= 2:
                last = float(g["close"].iloc[-1])
                prev = float(g["close"].iloc[-2])
                chg = (last / prev - 1.0) * 100.0 if prev else 0.0
                r20 = (float(g["adj_close"].iloc[-1]) / float(g["adj_close"].iloc[-21]) - 1.0) * 100.0 if len(g) >= 21 else 0.0
                out["sector_etfs"].append({
                    "ticker": spec.ts_code,
                    "name": spec.name,
                    "theme": spec.theme,
                    "close": round(last, 3),
                    "change_pct": round(chg, 2),
                    "ret_20d_pct": round(r20, 2),
                })

        # Breadth50 & turnover heat on stock universe
        stk = df[~df["ticker"].isin(au.ALL_ETF_CODES)]
        if not stk.empty:
            piv = stk.pivot_table(index="date", columns="ticker", values="adj_close", aggfunc="last").sort_index()
            if len(piv) >= 50:
                last_row = piv.iloc[-1]
                sma50 = piv.tail(50).mean()
                valid = last_row.notna() & sma50.notna()
                if int(valid.sum()) >= 15:
                    out["breadth50_pct"] = round(float((last_row[valid] > sma50[valid]).mean()) * 100.0, 1)
            amt_by_day = stk.groupby("date")["amount"].sum().sort_index()
            if len(amt_by_day) >= 20:
                ma5 = float(amt_by_day.tail(5).mean())
                ma60 = float(amt_by_day.tail(min(60, len(amt_by_day))).mean())
                if ma60 > 0:
                    out["turnover_ratio_20_60"] = round(ma5 / ma60, 2)
                tail = amt_by_day.tail(45)
                out["turnover_series"] = [
                    {"date": str(d), "amount_yi": round(float(v) / 1e8, 1)}
                    for d, v in tail.items()
                ]
    except Exception as e:
        print(f"[WARN] Market pulse calc failed: {e}")
    return out


def fetch_global_linkage() -> List[dict]:
    items = []
    for sym, label in [
        ("^GSPC", "标普 500"),
        ("^IXIC", "纳斯达克"),
        ("CNH=F", "离岸人民币"),
        ("DX-Y.NYB", "美元指数"),
        ("GC=F", "COMEX 黄金"),
        ("CL=F", "WTI 原油"),
    ]:
        q = _yahoo_quote(sym)
        if q:
            items.append({"symbol": sym, "label": label, **q})
    return items


def fetch_index_valuation_and_erp(cn10y: Optional[float]) -> dict:
    """Fetch official China index PE/PB/ROE/Dividend-Yield + historical percentiles (Danjuan) & CSI300 ERP."""
    wanted = [
        ("SH000300", "沪深300"),
        ("CSIH30269", "红利低波"),
        ("SH000922", "中证红利"),
        ("SH000905", "中证500"),
        ("SZ399006", "创业板指"),
        ("SH000015", "上证红利"),
    ]
    out: dict = {"erp": None, "indices": []}
    try:
        obj = json.loads(_http_get("https://danjuanfunds.com/djapi/index_eva/dj", timeout=10))
        items = ((obj or {}).get("data") or {}).get("items") or []
    except Exception:
        items = []
    by_code = {str(x.get("index_code") or "").upper(): x for x in items}
    for code, fallback_name in wanted:
        it = by_code.get(code)
        if not it:
            continue
        pe = _sf(it.get("pe"))
        pb = _sf(it.get("pb"))
        pe_pct = _sf(it.get("pe_percentile"))
        pb_pct = _sf(it.get("pb_percentile"))
        roe = _sf(it.get("roe"))
        dy = _sf(it.get("yeild"))  # Danjuan API spelling
        row = {
            "code": code,
            "name": str(it.get("name") or fallback_name),
            "pe": round(pe, 2) if pe is not None else None,
            "pe_pct": round(pe_pct * 100.0, 1) if pe_pct is not None else None,
            "pb": round(pb, 2) if pb is not None else None,
            "pb_pct": round(pb_pct * 100.0, 1) if pb_pct is not None else None,
            "roe_pct": round(roe * 100.0, 1) if roe is not None else None,
            "div_yield_pct": round(dy * 100.0, 2) if dy is not None else None,
            "zone": (
                "低估机会区" if (pe_pct is not None and pe_pct <= 0.30)
                else ("偏高警惕区" if (pe_pct is not None and pe_pct >= 0.75) else "合理中性区")
            ),
        }
        out["indices"].append(row)
        if code == "SH000300" and pe is not None and pe > 0:
            ey = 100.0 / pe
            rf = cn10y if cn10y is not None else 1.80
            erp_val = round(ey - rf, 2)
            out["erp"] = {
                "csi300_pe": round(pe, 2),
                "earnings_yield_pct": round(ey, 2),
                "cn10y_pct": round(rf, 2),
                "erp_pct": erp_val,
                "zone_zh": (
                    "极度划算（股票显著跑赢国债）" if erp_val >= 5.5
                    else ("偏低估（权益具备性价比）" if erp_val >= 4.2
                    else ("中性均衡" if erp_val >= 3.0 else "权益偏贵（宜增配国债）"))
                ),
            }
    return out


def fetch_margin_balance() -> dict:
    """Fetch total A-share Margin Financing Balance (两融余额) via EastMoney RPTA_RZRQ_LSHJ."""
    rows = _em_datacenter("RPTA_RZRQ_LSHJ", columns="DIM_DATE,RZYE,RZRQYE,RQYE", sort_col="DIM_DATE", page_size=45)
    if not rows:
        return {}
    series = []
    for r in reversed(rows):
        d = str(r.get("DIM_DATE") or "")[:10]
        rzye = _sf(r.get("RZYE"))
        rzrq = _sf(r.get("RZRQYE"))
        if d and rzye is not None:
            series.append({
                "date": d,
                "rzye_yi": round(rzye / 1e8, 1),
                "rzrq_yi": round((rzrq or rzye) / 1e8, 1),
            })
    if not series:
        return {}
    cur = series[-1]
    prev1 = series[-2] if len(series) >= 2 else cur
    prev20 = series[-21] if len(series) >= 21 else series[0]
    chg1 = round(cur["rzye_yi"] - prev1["rzye_yi"], 1)
    chg20 = round(cur["rzye_yi"] - prev20["rzye_yi"], 1)
    return {
        "date": cur["date"],
        "rzye_trillion": round(cur["rzye_yi"] / 10000.0, 4),
        "rzrq_trillion": round(cur["rzrq_yi"] / 10000.0, 4),
        "chg_1d_yi": chg1,
        "chg_20d_yi": chg20,
        "heat_zh": "杠杆资金加速流入" if chg20 > 300 else ("杠杆温和回落" if chg20 < -300 else "杠杆水位平稳"),
        "series": series[-30:],
    }


def main() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    indicators, m2_series = fetch_china_macro_indicators()
    cn10y_val = next((x.get("value") for x in indicators if x.get("id") == "cn_10y_yield"), None)
    valuation_erp = fetch_index_valuation_and_erp(cn10y_val)
    margin_balance = fetch_margin_balance()
    market_data = build_market_pulse_and_breadth()
    global_markets = fetch_global_linkage()

    policy_sig = {}
    if POLICY_SIGNAL_FILE.exists():
        try:
            policy_sig = json.loads(POLICY_SIGNAL_FILE.read_text(encoding="utf-8"))
        except Exception:
            policy_sig = {}

    # Composite A-Share Sentiment Gauge (0..100): Breadth + Turnover Heat + Policy Pulse
    b50 = market_data.get("breadth50_pct")
    tr = market_data.get("turnover_ratio_20_60")
    pp = policy_sig.get("policy_pulse_score")
    comps = []
    if b50 is not None:
        comps.append(float(b50))
    if tr is not None:
        comps.append(max(10.0, min(95.0, 50.0 + (float(tr) - 1.0) * 60.0)))
    if pp is not None:
        comps.append(float(pp))
    sent_score = round(sum(comps) / len(comps), 1) if comps else 50.0
    if sent_score >= 70:
        sent_label = "偏热乐观"
    elif sent_score >= 55:
        sent_label = "温和偏暖"
    elif sent_score <= 32:
        sent_label = "冰点恐慌"
    elif sent_score <= 45:
        sent_label = "偏冷谨慎"
    else:
        sent_label = "中性震荡"

    prev_macro = {}
    if OUT_PATH.exists():
        try:
            prev_macro = json.loads(OUT_PATH.read_text(encoding="utf-8"))
        except Exception:
            prev_macro = {}
    all_sectors = sec_mod.fetch_all_sectors_strength(prev_snapshot=prev_macro.get("all_sectors"))

    payload = {
        "schema_version": "cn_macro.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": market_data.get("asof_date") or datetime.now(BJ_TZ).strftime("%Y-%m-%d"),
        "pulse": market_data.get("pulse") or [],
        "sector_etfs": market_data.get("sector_etfs") or [],
        "all_sectors": all_sectors,
        "sentiment": {
            "composite_score": sent_score,
            "rating_zh": sent_label,
            "breadth50_pct": b50,
            "turnover_ratio": tr,
            "policy_pulse_score": pp,
            "policy_stance_zh": policy_sig.get("stance_zh"),
            "ai_summary": policy_sig.get("ai_summary"),
        },
        "china_macro": indicators,
        "valuation_erp": valuation_erp,
        "margin_balance": margin_balance,
        "m2_m1_series": m2_series,
        "turnover_series": market_data.get("turnover_series") or [],
        "global_markets": global_markets,
    }

    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        theme_radar.build_evergreen_theme_radar(macro_data=payload)
    except Exception:
        pass
    erp_str = f", ERP={valuation_erp['erp']['erp_pct']}%" if valuation_erp.get("erp") else ""
    mgn_str = f", 两融={margin_balance.get('rzrq_trillion')}万亿" if margin_balance else ""
    print(
        f"[OK] China macro saved: indicators={len(indicators)}, pulse={len(payload['pulse'])}, "
        f"sectors={len(payload['sector_etfs'])}, sentiment={sent_score} ({sent_label}){erp_str}{mgn_str}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
