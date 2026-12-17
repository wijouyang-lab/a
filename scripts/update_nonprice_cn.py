#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Incremental Zero-Key Updater for China 10Y Macro History & PIT Quarterly Fundamentals.

Keeps A17/A18/A19/A20 non-price data permanently fresh in GitHub Actions (zero API key):
  1. Daily  : Merges latest China Treasury Yield Curve (2Y/5Y/10Y/30Y, US10Y) + M1/M2/PMI/CPI/PPI
              into data/cn_macro_history_10y.json (< 3 seconds).
  2. Weekly : Merges latest 6 quarterly filings (with exact NOTICE_DATE, never overwriting prior
              historical notice_date) into data/cn_fundamentals_pit.csv.gz (~6 seconds).
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_universe as au

FUND_OUT = ROOT / "data" / "cn_fundamentals_pit.csv.gz"
MACRO_OUT = ROOT / "data" / "cn_macro_history_10y.json"
BJ_TZ = timezone(timedelta(hours=8))

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
}


def _get_json(url: str, timeout: int = 12) -> dict:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def _fetch_em(report_name: str, sort_col: str, page_size: int = 120) -> List[dict]:
    params = urllib.parse.urlencode({
        "reportName": report_name,
        "columns": "ALL",
        "sortColumns": sort_col,
        "sortTypes": "-1",
        "pageNumber": "1",
        "pageSize": str(page_size),
    })
    url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?{params}"
    try:
        obj = _get_json(url, timeout=12)
        return ((obj or {}).get("result") or {}).get("data") or []
    except Exception:
        return []


def update_macro_history(root: Path = ROOT) -> dict:
    out_p = root / "data" / "cn_macro_history_10y.json"
    blob = json.loads(out_p.read_text(encoding="utf-8")) if out_p.exists() else {
        "yield_curve": [], "money": [], "pmi": [], "cpi": [], "ppi": [],
    }

    def _merge(existing: List[dict], fresh: List[dict], key: str) -> List[dict]:
        by_k: Dict[str, dict] = {str(r[key]): r for r in existing if r.get(key)}
        for r in fresh:
            k = str(r.get(key) or "")
            if k >= "2016-01-01":
                by_k[k] = r
        return [by_k[k] for k in sorted(by_k.keys())]

    yc_fresh = []
    for r in _fetch_em("RPTA_WEB_TREASURYYIELD", "SOLAR_DATE", page_size=120):
        d = str(r.get("SOLAR_DATE") or "")[:10]
        if d >= "2016-01-01":
            yc_fresh.append({
                "date": d,
                "cn2y": r.get("EMM00588704"),
                "cn5y": r.get("EMM00166462"),
                "cn10y": r.get("EMM00166466"),
                "cn30y": r.get("EMM00166469"),
                "cn_slope_10_2": r.get("EMM01276014"),
                "us10y": r.get("EMG00001310"),
            })
    if yc_fresh:
        blob["yield_curve"] = _merge(blob.get("yield_curve") or [], yc_fresh, "date")

    m_fresh = [
        {"report_date": str(r.get("REPORT_DATE") or "")[:10], "m2": r.get("BASIC_CURRENCY_SAME"), "m1": r.get("CURRENCY_SAME")}
        for r in _fetch_em("RPT_ECONOMY_CURRENCY_SUPPLY", "REPORT_DATE", page_size=24)
        if str(r.get("REPORT_DATE") or "")[:10] >= "2016-01-01"
    ]
    if m_fresh:
        blob["money"] = _merge(blob.get("money") or [], m_fresh, "report_date")

    pmi_fresh = [
        {"report_date": str(r.get("REPORT_DATE") or "")[:10], "pmi_mfg": r.get("MAKE_INDEX"), "pmi_nonmfg": r.get("NMAKE_INDEX")}
        for r in _fetch_em("RPT_ECONOMY_PMI", "REPORT_DATE", page_size=24)
        if str(r.get("REPORT_DATE") or "")[:10] >= "2016-01-01"
    ]
    if pmi_fresh:
        blob["pmi"] = _merge(blob.get("pmi") or [], pmi_fresh, "report_date")

    cpi_fresh = [
        {"report_date": str(r.get("REPORT_DATE") or "")[:10], "cpi_yoy": r.get("NATIONAL_SAME")}
        for r in _fetch_em("RPT_ECONOMY_CPI", "REPORT_DATE", page_size=24)
        if str(r.get("REPORT_DATE") or "")[:10] >= "2016-01-01"
    ]
    if cpi_fresh:
        blob["cpi"] = _merge(blob.get("cpi") or [], cpi_fresh, "report_date")

    ppi_fresh = [
        {
            "report_date": str(r.get("REPORT_DATE") or "")[:10],
            "ppi_yoy": (float(r["BASE"]) - 100.0 if r.get("BASE") and float(r["BASE"]) > 50 else r.get("BASE")),
        }
        for r in _fetch_em("RPT_ECONOMY_PPI", "REPORT_DATE", page_size=24)
        if str(r.get("REPORT_DATE") or "")[:10] >= "2016-01-01" and r.get("BASE") is not None
    ]
    if pmi_fresh or ppi_fresh:
        if ppi_fresh:
            blob["ppi"] = _merge(blob.get("ppi") or [], ppi_fresh, "report_date")

    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(blob, ensure_ascii=False), encoding="utf-8")
    last_yc = blob["yield_curve"][-1]["date"] if blob.get("yield_curve") else "-"
    print(
        f"[NonPrice Macro] yield_curve={len(blob.get('yield_curve', []))}d (latest {last_yc}), "
        f"money={len(blob.get('money', []))}m, pmi={len(blob.get('pmi', []))}m"
    )
    return blob


def _fetch_recent_pit(ts_code: str, page_size: int = 6) -> List[dict]:
    code = ts_code.split(".")[0]
    params = urllib.parse.urlencode({
        "reportName": "RPT_LICO_FN_CPD",
        "columns": "SECUCODE,REPORTDATE,NOTICE_DATE,UPDATE_DATE,BASIC_EPS,BPS,WEIGHTAVG_ROE,XSMLL,YSTZ,SJLTZ,YSHZ,SJLHZ,MGJYXJJE,ZXGXL,PARENT_NETPROFIT,TOTAL_OPERATE_INCOME",
        "filter": f'(SECURITY_CODE="{code}")',
        "sortColumns": "REPORTDATE",
        "sortTypes": "-1",
        "pageNumber": "1",
        "pageSize": str(page_size),
    })
    url = f"https://datacenter-web.eastmoney.com/api/data/v1/get?{params}"
    try:
        obj = _get_json(url, timeout=10)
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


def update_pit_fundamentals(root: Path = ROOT) -> int:
    out_p = root / "data" / "cn_fundamentals_pit.csv.gz"
    uni_p = root / "cn_universe.csv"
    if uni_p.exists():
        stock_codes = sorted(pd.read_csv(uni_p)["ts_code"].astype(str).str.upper().unique())
    else:
        stock_codes = sorted({c for c, _, _ in au.SEED_ASHARE_STOCKS})

    fresh_rows: List[dict] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(_fetch_recent_pit, c, 6): c for c in stock_codes}
        for fut in as_completed(futs):
            try:
                fresh_rows.extend(fut.result())
            except Exception:
                pass
    if not fresh_rows:
        print("[NonPrice PIT] No fresh filings fetched; preserving existing archive.")
        return 0

    existing = pd.read_csv(out_p, dtype={"ticker": str, "report_date": str, "notice_date": str}) if out_p.exists() else pd.DataFrame()
    fdf = pd.DataFrame(fresh_rows)
    # Keep existing rows FIRST so original causal notice_date is NEVER overwritten by later restatements!
    merged = pd.concat([existing, fdf], ignore_index=True) if not existing.empty else fdf
    merged = merged.drop_duplicates(subset=["ticker", "report_date"], keep="first")
    merged = merged.sort_values(["ticker", "notice_date", "report_date"]).reset_index(drop=True)
    added = len(merged) - len(existing)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    merged.to_csv(out_p, index=False, compression="gzip", encoding="utf-8")
    print(f"[NonPrice PIT] Total {len(merged):,} quarterly filings (+{added} new, latest notice {merged['notice_date'].max()})")
    return added


def main() -> int:
    ap = argparse.ArgumentParser(description="Incremental updater for China 10Y macro & PIT fundamentals.")
    ap.add_argument("--macro-only", action="store_true", help="Only update CN yield curve & monthly macro")
    ap.add_argument("--force-pit", action="store_true", help="Always refresh recent quarterly PIT filings")
    args = ap.parse_args()

    update_macro_history(ROOT)
    # Refresh PIT filings on --force-pit or every Monday/Friday (zero extra load mid-week)
    dow = datetime.now(BJ_TZ).weekday()  # 0=Mon, 4=Fri
    if not args.macro_only and (args.force_pit or dow in (0, 4)):
        update_pit_fundamentals(ROOT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
