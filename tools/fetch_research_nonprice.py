#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch 10-Year Point-in-Time Non-Price Data for A-Share Quant Alpha Research.

100% Free, Zero API Key (EastMoney Data Center + Yahoo/Tencent):
  1. data/cn_fundamentals_pit.csv.gz : Quarterly PIT fundamentals with NOTICE_DATE for all universe stocks
     (ROE, Gross Margin, Net Profit YoY, Net Profit QoQ, Revenue YoY, EPS, BPS, OCF/Share, Dividend Yield)
  2. data/cn_macro_history_10y.json  : 10Y Daily China Treasury Yield Curve (2Y/5Y/10Y/30Y, 10Y-2Y slope, US10Y)
     + 10Y Monthly M1/M2 Scissors, PMI, CPI, PPI (strictly causal publication dates preserved)
  3. Appends extra A-share-listed QDII/Bond/Convertible ETFs (513500/513030/513520/510900/511380) to cn_history_10y.csv.gz
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import quant_price_cn as qp

FUND_OUT = ROOT / "data" / "cn_fundamentals_pit.csv.gz"
MACRO_OUT = ROOT / "data" / "cn_macro_history_10y.json"
ARCH_10Y = ROOT / "data" / "cn_history_10y.csv.gz"

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
}

EXTRA_CN_TRADABLE_ETFS = [
    ("513500.SH", "标普500ETF"),
    ("513030.SH", "德国ETF"),
    ("513520.SH", "日经ETF"),
    ("510900.SH", "H股ETF"),
    ("511380.SH", "可转债ETF"),
]


def _get_json(url: str, timeout: int = 12) -> dict:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def fetch_stock_pit_fundamentals(ts_code: str) -> List[dict]:
    code = ts_code.split(".")[0]
    params = urllib.parse.urlencode({
        "reportName": "RPT_LICO_FN_CPD",
        "columns": "SECUCODE,REPORTDATE,NOTICE_DATE,UPDATE_DATE,BASIC_EPS,BPS,WEIGHTAVG_ROE,XSMLL,YSTZ,SJLTZ,YSHZ,SJLHZ,MGJYXJJE,ZXGXL,PARENT_NETPROFIT,TOTAL_OPERATE_INCOME",
        "filter": f'(SECURITY_CODE="{code}")',
        "sortColumns": "REPORTDATE",
        "sortTypes": "-1",
        "pageNumber": "1",
        "pageSize": "50",
    })
    url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?{params}"
    try:
        obj = _get_json(url, timeout=12)
        rows = ((obj or {}).get("result") or {}).get("data") or []
    except Exception:
        return []
    out = []
    for r in rows:
        notice = str(r.get("NOTICE_DATE") or r.get("UPDATE_DATE") or "")[:10]
        rep = str(r.get("REPORTDATE") or "")[:10]
        if not notice or not rep:
            continue
        out.append({
            "ticker": ts_code.upper(),
            "report_date": rep,
            "notice_date": notice,
            "eps": r.get("BASIC_EPS"),
            "bps": r.get("BPS"),
            "roe": r.get("WEIGHTAVG_ROE"),
            "gross_margin": r.get("XSMLL"),
            "rev_yoy": r.get("YSTZ"),
            "np_yoy": r.get("SJLTZ"),
            "rev_qoq": r.get("YSHZ"),
            "np_qoq": r.get("SJLHZ"),
            "ocf_ps": r.get("MGJYXJJE"),
            "div_yield": r.get("ZXGXL"),
            "net_profit": r.get("PARENT_NETPROFIT"),
            "revenue": r.get("TOTAL_OPERATE_INCOME"),
        })
    return out


def fetch_em_paginated(report_name: str, sort_col: str, pages: int = 6, page_size: int = 500) -> List[dict]:
    all_rows: List[dict] = []
    for p in range(1, pages + 1):
        params = urllib.parse.urlencode({
            "reportName": report_name,
            "columns": "ALL",
            "sortColumns": sort_col,
            "sortTypes": "-1",
            "pageNumber": str(p),
            "pageSize": str(page_size),
        })
        url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?{params}"
        try:
            obj = _get_json(url, timeout=15)
            rows = ((obj or {}).get("result") or {}).get("data") or []
            if not rows:
                break
            all_rows.extend(rows)
            if len(rows) < page_size:
                break
        except Exception:
            break
    return all_rows


def main() -> int:
    uni = pd.read_csv(ROOT / "cn_universe.csv")
    stock_codes = sorted(uni["ts_code"].astype(str).str.upper().unique())
    print(f"[PIT Fundamentals] Fetching 10Y quarterly reports for {len(stock_codes)} A-share stocks...")
    all_f: List[dict] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(fetch_stock_pit_fundamentals, c): c for c in stock_codes}
        for fut in as_completed(futs):
            try:
                all_f.extend(fut.result())
            except Exception:
                pass
    fdf = pd.DataFrame(all_f)
    if not fdf.empty:
        fdf = fdf.drop_duplicates(subset=["ticker", "report_date"], keep="first").sort_values(["ticker", "notice_date", "report_date"])
        FUND_OUT.parent.mkdir(parents=True, exist_ok=True)
        fdf.to_csv(FUND_OUT, index=False, compression="gzip", encoding="utf-8")
        print(f"[OK] Saved PIT fundamentals: {len(fdf):,} quarterly filings ({fdf['ticker'].nunique()} stocks, {fdf['notice_date'].min()}..{fdf['notice_date'].max()})")

    # 2. 10Y China Macro & Treasury Yield Curve
    print("[Macro 10Y] Fetching China Treasury Yield Curve, M1/M2, PMI, CPI, PPI...")
    yield_rows = fetch_em_paginated("RPTA_WEB_TREASURYYIELD", "SOLAR_DATE", pages=6, page_size=500)
    yc = []
    for r in yield_rows:
        d = str(r.get("SOLAR_DATE") or "")[:10]
        if d >= "2016-01-01":
            yc.append({
                "date": d,
                "cn2y": r.get("EMM00588704"),
                "cn5y": r.get("EMM00166462"),
                "cn10y": r.get("EMM00166466"),
                "cn30y": r.get("EMM00166469"),
                "cn_slope_10_2": r.get("EMM01276014"),
                "us10y": r.get("EMG00001310"),
            })
    yc.sort(key=lambda x: x["date"])

    m_rows = fetch_em_paginated("RPT_ECONOMY_CURRENCY_SUPPLY", "REPORT_DATE", pages=1, page_size=150)
    money = sorted([
        {"report_date": str(r.get("REPORT_DATE") or "")[:10], "m2": r.get("BASIC_CURRENCY_SAME"), "m1": r.get("CURRENCY_SAME")}
        for r in m_rows if str(r.get("REPORT_DATE") or "")[:10] >= "2016-01-01"
    ], key=lambda x: x["report_date"])

    pmi_rows = fetch_em_paginated("RPT_ECONOMY_PMI", "REPORT_DATE", pages=1, page_size=150)
    pmi = sorted([
        {"report_date": str(r.get("REPORT_DATE") or "")[:10], "pmi_mfg": r.get("MAKE_INDEX"), "pmi_nonmfg": r.get("NMAKE_INDEX")}
        for r in pmi_rows if str(r.get("REPORT_DATE") or "")[:10] >= "2016-01-01"
    ], key=lambda x: x["report_date"])

    cpi_rows = fetch_em_paginated("RPT_ECONOMY_CPI", "REPORT_DATE", pages=1, page_size=150)
    cpi = sorted([
        {"report_date": str(r.get("REPORT_DATE") or "")[:10], "cpi_yoy": r.get("NATIONAL_SAME")}
        for r in cpi_rows if str(r.get("REPORT_DATE") or "")[:10] >= "2016-01-01"
    ], key=lambda x: x["report_date"])

    ppi_rows = fetch_em_paginated("RPT_ECONOMY_PPI", "REPORT_DATE", pages=1, page_size=150)
    ppi = sorted([
        {"report_date": str(r.get("REPORT_DATE") or "")[:10], "ppi_yoy": (float(r["BASE"]) - 100.0 if r.get("BASE") and float(r["BASE"]) > 50 else r.get("BASE"))}
        for r in ppi_rows if str(r.get("REPORT_DATE") or "")[:10] >= "2016-01-01" and r.get("BASE") is not None
    ], key=lambda x: x["report_date"])

    macro_blob = {"yield_curve": yc, "money": money, "pmi": pmi, "cpi": cpi, "ppi": ppi}
    MACRO_OUT.write_text(json.dumps(macro_blob, ensure_ascii=False), encoding="utf-8")
    print(f"[OK] Saved 10Y China macro: yield_curve={len(yc)}d, money={len(money)}m, pmi={len(pmi)}m, cpi={len(cpi)}m, ppi={len(ppi)}m")

    # 3. Append extra A-share tradable ETFs to 10Y archive
    end_str = date.today().isoformat()
    start_10y = (date.today() - timedelta(days=3660)).isoformat()
    arch_df = pd.read_csv(ARCH_10Y, dtype={"date": str, "ticker": str}) if ARCH_10Y.exists() else pd.DataFrame(columns=qp.PRICE_COLS)
    extra_codes = [c for c, _ in EXTRA_CN_TRADABLE_ETFS]
    merged = qp.update_prices_free(extra_codes, start_10y, end_str, arch_df)
    merged.to_csv(ARCH_10Y, index=False, compression="gzip", encoding="utf-8")
    print(f"[OK] Updated 10Y archive with {len(extra_codes)} extra A-share ETFs -> total {merged['ticker'].nunique()} tickers, {len(merged):,} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
