#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A-Share 15-Minute Intraday Real-Time Quote Refresher (Tencent + Sina Free Snapshot API).

Zero API key, < 1 second per refresh!
Strictly read-only on trading ledger CSVs (never triggers intraday buys/sells or mutates EOD history).
Updates:
  1. dashboard/data/macro_cn.json      -> live intraday prices & % changes for 6-benchmark pulse + 10 policy sector ETFs
  2. dashboard/data/a_strategy.json    -> live intraday mark-to-market of open positions, unrealized P&L, estimated equity

Designed to be triggered every 15 minutes during A-share trading hours
(09:30-11:30 & 13:00-15:00 Beijing Time, Mon-Fri) via cron-job.org -> intraday-quotes.yml.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import a_universe as au
from dashboard import fetch_sectors_cn as sec_mod
from dashboard import evergreen_theme_radar_cn as theme_radar

DATA_DIR = REPO_ROOT / "dashboard" / "data"
MACRO_PATH = DATA_DIR / "macro_cn.json"
STRAT_PATH = DATA_DIR / "a_strategy.json"
BJ_TZ = timezone(timedelta(hours=8))

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36",
    "Referer": "https://gu.qq.com/",
}


def _tx_sym(ts_code: str) -> str:
    code, mkt = ts_code.upper().split(".")
    return ("sh" if mkt == "SH" else "sz") + code


def fetch_tencent_quotes(ts_codes: List[str], timeout: int = 10) -> Dict[str, dict]:
    """Batch-fetch real-time A-share & ETF snapshots from Tencent qt.gtimg.cn."""
    out: Dict[str, dict] = {}
    uniq = sorted({c.upper().strip() for c in ts_codes if "." in c})
    if not uniq:
        return out
    # Batch 40 tickers per HTTP request
    for i in range(0, len(uniq), 40):
        batch = uniq[i : i + 40]
        sym_to_ts = {_tx_sym(c): c for c in batch}
        url = "https://qt.gtimg.cn/q=" + ",".join(sym_to_ts.keys())
        req = urllib.request.Request(url, headers=UA)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("gbk", errors="ignore")
        except Exception:
            continue
        for line in raw.splitlines():
            m = re.match(r'^v_([a-z]{2}\d{6})="(.*)";?$', line.strip())
            if not m:
                continue
            sym, payload = m.group(1), m.group(2)
            ts_code = sym_to_ts.get(sym)
            if not ts_code:
                continue
            f = payload.split("~")
            if len(f) < 33:
                continue
            try:
                price = float(f[3])
                prev_close = float(f[4])
                open_px = float(f[5])
                if price <= 0:
                    continue
                chg_pct = ((price / prev_close - 1.0) * 100.0) if prev_close > 0 else float(f[32] or 0.0)
                qtime = str(f[30]) if len(f) > 30 else ""
                out[ts_code] = {
                    "price": round(price, 4),
                    "prev_close": round(prev_close, 4),
                    "open": round(open_px, 4),
                    "change_pct": round(chg_pct, 2),
                    "quote_time": qtime,
                    "source": "tencent_rt",
                }
            except Exception:
                continue
    return out


def fetch_sina_quotes(ts_codes: List[str], timeout: int = 10) -> Dict[str, dict]:
    """Secondary fallback via Sina Finance hq.sinajs.cn."""
    out: Dict[str, dict] = {}
    uniq = sorted({c.upper().strip() for c in ts_codes if "." in c})
    if not uniq:
        return out
    sym_to_ts = {_tx_sym(c): c for c in uniq}
    url = "https://hq.sinajs.cn/list=" + ",".join(sym_to_ts.keys())
    req = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"], "Referer": "https://finance.sina.com.cn/"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("gbk", errors="ignore")
    except Exception:
        return out
    for line in raw.splitlines():
        m = re.match(r'^var hq_str_([a-z]{2}\d{6})="(.*)";?$', line.strip())
        if not m:
            continue
        sym, payload = m.group(1), m.group(2)
        ts_code = sym_to_ts.get(sym)
        if not ts_code or not payload:
            continue
        f = payload.split(",")
        if len(f) < 32:
            continue
        try:
            open_px = float(f[1])
            prev_close = float(f[2])
            price = float(f[3])
            if price <= 0:
                continue
            chg_pct = ((price / prev_close - 1.0) * 100.0) if prev_close > 0 else 0.0
            out[ts_code] = {
                "price": round(price, 4),
                "prev_close": round(prev_close, 4),
                "open": round(open_px, 4),
                "change_pct": round(chg_pct, 2),
                "quote_time": f"{f[30]} {f[31]}",
                "source": "sina_rt",
            }
        except Exception:
            continue
    return out


def fetch_etf_premiums(ts_codes: List[str], quotes: Dict[str, dict]) -> List[dict]:
    """Compute real-time ETF / QDII premium rate vs official EastMoney NAV (DWJZ) + subscription status."""
    etf_codes = sorted({c.upper() for c in ts_codes if au.is_etf(c) and c.upper() != au.SAFE_CASH_ETF})
    if not etf_codes:
        return []

    def _one(tk: str):
        code = tk.split(".")[0]
        url = f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={code}&pageIndex=1&pageSize=2"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": UA["User-Agent"], "Referer": "https://fundf10.eastmoney.com/"},
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="ignore"))
            lst = ((obj or {}).get("Data") or {}).get("LSJZList") or []
            if not lst:
                return None
            r0 = lst[0]
            nav = float(r0.get("DWJZ") or 0.0)
            nav_date = str(r0.get("FSRQ") or "")
            sgzt = str(r0.get("SGZT") or "")
            if nav <= 0:
                return None
            q = quotes.get(tk)
            mkt_px = float(q["price"]) if q else 0.0
            if mkt_px <= 0:
                return None
            prem = round((mkt_px / nav - 1.0) * 100.0, 2)
            lvl = "red" if (prem >= 5.0 or prem <= -3.0) else ("warn" if prem >= 2.0 else "ok")
            return {
                "ticker": tk,
                "name": au.get_asset_name(tk),
                "market_price": round(mkt_px, 4),
                "nav": round(nav, 4),
                "nav_date": nav_date,
                "premium_pct": prem,
                "sub_status": sgzt,
                "alert_level": lvl,
            }
        except Exception:
            return None

    out: List[dict] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(_one, tk): tk for tk in etf_codes}
        for fut in as_completed(futs):
            res = fut.result()
            if res:
                out.append(res)
    out.sort(key=lambda x: abs(float(x.get("premium_pct") or 0.0)), reverse=True)
    return out


def main() -> int:
    now_iso = datetime.now(BJ_TZ).replace(microsecond=0).isoformat()
    today_str = now_iso[:10]

    macro = json.loads(MACRO_PATH.read_text(encoding="utf-8")) if MACRO_PATH.exists() else None
    strat = json.loads(STRAT_PATH.read_text(encoding="utf-8")) if STRAT_PATH.exists() else None

    needed: List[str] = [e.ts_code for e in au.ETF_SPECS]
    if strat:
        for p in (strat.get("portfolio") or {}).get("positions") or []:
            if p.get("ticker"):
                needed.append(str(p["ticker"]))

    quotes = fetch_tencent_quotes(needed)
    missing = [c for c in needed if c.upper() not in quotes]
    if missing:
        quotes.update(fetch_sina_quotes(missing))

    if not quotes:
        print("[WARN] Intraday quote fetch returned 0 symbols; keeping previous snapshots.")
        return 0

    # 1. Update macro_cn.json pulse & 10 sector ETFs
    if macro:
        for item in macro.get("pulse") or []:
            q = quotes.get(str(item.get("ticker") or "").upper())
            if q:
                item["value"] = round(q["price"], 3)
                item["change_pct"] = q["change_pct"]
                item["date"] = today_str
        for item in macro.get("sector_etfs") or []:
            q = quotes.get(str(item.get("ticker") or "").upper())
            if q:
                item["close"] = round(q["price"], 3)
                item["change_pct"] = q["change_pct"]
        all_sec = sec_mod.fetch_all_sectors_strength(prev_snapshot=macro.get("all_sectors"))
        if all_sec and all_sec.get("sectors"):
            macro["all_sectors"] = all_sec
            try:
                theme_radar.build_evergreen_theme_radar(macro_data=macro)
            except Exception:
                pass
        macro["intraday_updated_at"] = now_iso
        macro["generated_at"] = now_iso
        MACRO_PATH.write_text(json.dumps(macro, indent=2, ensure_ascii=False), encoding="utf-8")

    # 2. Update a_strategy.json live intraday valuation (read-only on EOD ledger CSVs!)
    if strat:
        port = strat.get("portfolio") or {}
        cash = float(port.get("cash") or 0.0)
        init_cap = float(port.get("initial_capital") or 500000.0)
        positions = port.get("positions") or []
        if positions:
            tot_mv = 0.0
            for p in positions:
                tk = str(p.get("ticker") or "").upper()
                sh = int(p.get("shares") or 0)
                ep = float(p.get("entry_price") or 0.0)
                q = quotes.get(tk)
                lp = q["price"] if q else float(p.get("last_price") or ep)
                mv = round(sh * lp, 2)
                upnl = round((lp - ep) * sh, 2)
                upct = round((lp / ep - 1.0) * 100.0, 2) if ep > 0 else 0.0
                p["last_price"] = round(lp, 4)
                p["market_value"] = mv
                p["unrealized_pnl"] = upnl
                p["unrealized_pnl_pct"] = upct
                tot_mv += mv
            eq = round(cash + tot_mv, 2)
            for p in positions:
                p["weight_pct"] = round((float(p["market_value"]) / eq * 100.0), 2) if eq > 0 else 0.0
            port["equity"] = eq
            port["return_pct"] = round((eq / init_cap - 1.0) * 100.0, 2)
        port["last_update"] = now_iso
        # Compute real-time ETF/QDII premium guardrail for all open ETF positions + all QDII sister groups
        sister_all = [m for members in au.QDII_SISTER_GROUPS.values() for m in members]
        prem_targets = [str(p.get("ticker")) for p in positions if p.get("ticker")] + sister_all + [
            "518880.SH", "511090.SH", "512890.SH", "159985.SZ", "515220.SH"
        ]
        prems = fetch_etf_premiums(prem_targets, quotes)
        if prems:
            strat["etf_premiums"] = prems
            prem_by_tk = {x["ticker"]: x for x in prems}
            best_picks = []
            for gname, members in au.QDII_SISTER_GROUPS.items():
                avail = [prem_by_tk[m] for m in members if m in prem_by_tk]
                if avail:
                    avail.sort(key=lambda r: float(r.get("premium_pct") or 999.0))
                    lo, hi = avail[0], avail[-1]
                    best_picks.append({
                        "group": gname,
                        "cheapest_ticker": lo["ticker"],
                        "cheapest_name": lo["name"],
                        "cheapest_premium_pct": lo["premium_pct"],
                        "priciest_ticker": hi["ticker"],
                        "priciest_premium_pct": hi["premium_pct"],
                        "spread_pct": round(float(hi["premium_pct"]) - float(lo["premium_pct"]), 2),
                        "all_bubble": float(lo["premium_pct"]) >= 8.0,
                    })
            strat["qdii_best_picks"] = best_picks
        rt = strat.setdefault("runtime", {})
        rt["intraday_quote_at"] = now_iso
        rt["intraday_refreshed_at"] = now_iso
        rt["intraday_quotes_count"] = len(quotes)
        STRAT_PATH.write_text(json.dumps(strat, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"[Intraday] Refreshed {len(quotes)} real-time A-share quotes at {now_iso}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
