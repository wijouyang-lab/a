#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A-Share Ex-Dividend / Bonus Split Shield (`dividend_shield_cn.py`).

1. Fetches live & upcoming A-share dividend/bonus announcements from EastMoney zero-key
   `RPT_SHAREBONUS_DET` endpoint for all open holdings in `a_ledger_positions.csv`.
2. Computes verified in-transit ex-dividend cash (`ex_div_cash_exempt_cny`) so NAV drift
   kill-switches exempt genuine ex-dividend drops rather than false-halting.
3. Exports `dashboard/data/dividends_cn.json` consumed by `index.html` holding banner
   and `a_paper_ledger.py` kill-switch guard.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_universe as au

POS_FILE = ROOT / "a_ledger_positions.csv"
OUT_FILE = ROOT / "dashboard" / "data" / "dividends_cn.json"
BJ_TZ = timezone(timedelta(hours=8))


def _http_get_json(url: str, timeout: int = 10) -> dict:
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
    last_err: Optional[Exception] = None
    for direct in (True, False):
        try:
            req = urllib.request.Request(url, headers=headers)
            if direct:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=timeout) as r:
                    return json.loads(r.read().decode("utf-8", errors="ignore"))
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", errors="ignore"))
        except Exception as e:
            last_err = e
    if last_err:
        raise last_err
    return {}


def _fetch_em_dividends_for_codes(codes_6: List[str]) -> List[dict]:
    if not codes_6:
        return []
    in_list = ",".join(f'"{c}"' for c in codes_6)
    filt = urllib.parse.quote(f'(SECURITY_CODE in ({in_list}))')
    url = (
        "https://datacenter-web.eastmoney.com/api/data/v1/get"
        f"?reportName=RPT_SHAREBONUS_DET&columns=SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE,"
        f"EX_DIVIDEND_DATE,EQUITY_RECORD_DATE,PAY_CASH_DATE,PRETAX_BONUS_RMB,BONUS_IT_RATIO,"
        f"PLAN_NOTICE_DATE,ASSIGN_PROGRESS&filter={filt}&pageNumber=1&pageSize=60"
        "&sortTypes=-1&sortColumns=REPORT_DATE"
    )
    raw = _http_get_json(url, timeout=12)
    return ((raw.get("result") or {}).get("data")) or []


def build_dividend_shield(
    root: Path = ROOT,
    out_path: Optional[Path] = None,
    today_override: Optional[date] = None,
) -> Dict[str, Any]:
    pos_p = root / "a_ledger_positions.csv"
    target = out_path or (root / "dashboard" / "data" / "dividends_cn.json")
    today_d = today_override or datetime.now(BJ_TZ).date()

    open_stocks: Dict[str, dict] = {}
    if pos_p.exists():
        try:
            pdf = pd.read_csv(pos_p)
            if not pdf.empty and "status" in pdf.columns:
                pdf = pdf[pdf["status"].astype(str).str.upper() == "OPEN"]
            for _, r in pdf.iterrows():
                tk = str(r.get("ticker") or "").upper().strip()
                if not tk or au.is_etf(tk):
                    continue
                code6 = tk.split(".")[0]
                open_stocks[code6] = {
                    "ticker": tk,
                    "name": str(r.get("name") or tk),
                    "shares": int(float(r.get("shares") or 0)),
                    "last_price": float(r.get("last_price") or r.get("entry_price") or 0.0),
                }
        except Exception:
            pass

    prev = {}
    if target.exists():
        try:
            prev = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            prev = {}

    raw_rows: List[dict] = []
    fetch_ok = False
    try:
        raw_rows = _fetch_em_dividends_for_codes(sorted(open_stocks.keys()))
        fetch_ok = True
    except Exception:
        raw_rows = []

    events: List[dict] = []
    seen = set()
    exempt_cash_cny = 0.0

    for row in raw_rows:
        code6 = str(row.get("SECURITY_CODE") or "").strip()
        if code6 not in open_stocks:
            continue
        ex_raw = str(row.get("EX_DIVIDEND_DATE") or "")[:10]
        rec_raw = str(row.get("EQUITY_RECORD_DATE") or "")[:10]
        pay_raw = str(row.get("PAY_CASH_DATE") or "")[:10]
        notice_raw = str(row.get("PLAN_NOTICE_DATE") or "")[:10]
        prog = str(row.get("ASSIGN_PROGRESS") or "").strip()
        cash_per_10 = float(row.get("PRETAX_BONUS_RMB") or 0.0)
        bonus_per_10 = float(row.get("BONUS_IT_RATIO") or 0.0)
        if cash_per_10 <= 0 and bonus_per_10 <= 0:
            continue

        dedup_k = (code6, ex_raw or notice_raw, round(cash_per_10, 4))
        if dedup_k in seen:
            continue
        seen.add(dedup_k)

        ex_d: Optional[date] = None
        try:
            if ex_raw and ex_raw != "None":
                ex_d = date.fromisoformat(ex_raw)
        except Exception:
            ex_d = None

        # Only track recent/upcoming events (-15d .. +60d around today) or pending implementation
        days_to_ex: Optional[int] = (ex_d - today_d).days if ex_d else None
        if days_to_ex is not None and (days_to_ex < -15 or days_to_ex > 60):
            continue
        if days_to_ex is None and "实施" not in prog and "预案" not in prog and "通过" not in prog:
            continue
        if days_to_ex is None and notice_raw:
            try:
                if (today_d - date.fromisoformat(notice_raw)).days > 120:
                    continue
            except Exception:
                pass

        info = open_stocks[code6]
        sh = info["shares"]
        gross_cash = round((sh / 10.0) * cash_per_10, 2)
        bonus_sh = int(round((sh / 10.0) * bonus_per_10))

        # Exempt NAV drift during ex-dividend window [ex_date, ex_date + 5d]
        in_transit = False
        if days_to_ex is not None and -5 <= days_to_ex <= 0:
            status_zh = "今日除息·现金在途(免熔断)" if days_to_ex == 0 else "已除息·红利在途(免熔断)"
            in_transit = True
            exempt_cash_cny += gross_cash
        elif days_to_ex is not None and days_to_ex > 0:
            status_zh = f"{days_to_ex}天后除权除息"
        elif days_to_ex is not None:
            status_zh = "近期已除权除息"
        else:
            status_zh = prog or "分红预案在途"

        events.append({
            "ticker": info["ticker"],
            "name": info["name"],
            "shares": sh,
            "cash_per_10": round(cash_per_10, 3),
            "bonus_per_10": round(bonus_per_10, 3),
            "expected_cash_cny": gross_cash,
            "expected_bonus_shares": bonus_sh,
            "record_date": rec_raw if rec_raw != "None" else None,
            "ex_dividend_date": ex_raw if ex_raw != "None" else None,
            "pay_date": pay_raw if pay_raw != "None" else None,
            "progress": prog,
            "days_to_ex": days_to_ex,
            "in_transit_exempt": in_transit,
            "status_zh": status_zh,
        })

    if not fetch_ok and prev.get("events"):
        events = prev.get("events") or []
        exempt_cash_cny = float(prev.get("ex_div_cash_exempt_cny") or 0.0)

    events.sort(key=lambda x: (0 if x.get("in_transit_exempt") else 1, x.get("days_to_ex") if x.get("days_to_ex") is not None else 999))

    payload = {
        "schema_version": "cn_dividend_shield.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": today_d.isoformat(),
        "source": "东财A股分红送转公告(RPT_SHAREBONUS_DET)" if fetch_ok else "缓存兜底",
        "tracked_stock_count": len(open_stocks),
        "active_events_count": len(events),
        "in_transit_count": sum(1 for e in events if e.get("in_transit_exempt")),
        "ex_div_cash_exempt_cny": round(exempt_cash_cny, 2),
        "events": events,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


if __name__ == "__main__":
    out = build_dividend_shield()
    print(
        f"[Dividend Shield CN] tracked={out['tracked_stock_count']} stocks, "
        f"events={out['active_events_count']}, in_transit_exempt=¥{out['ex_div_cash_exempt_cny']:,.2f}"
    )
