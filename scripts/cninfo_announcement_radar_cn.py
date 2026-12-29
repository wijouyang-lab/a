#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A-Share Sudden Corporate Announcement Risk Radar (巨潮/东财突发雷区公告扫描器).

Zero-API-key institutional equivalent of US SEC 8-K Radar for China A-shares:
  - Scans latest announcements for current CN-500000-001 holdings + core A-share stock watchlist
    via public EastMoney Announcement API (`np-anotice-stock.eastmoney.com`, official cninfo feed).
  - Flags 6 fatal A-share announcement categories:
      1. 立案调查 / 行政处罚 (CRITICAL)
      2. ST / 退市风险警示 (CRITICAL)
      3. 业绩预亏 / 下修 / 商誉减值 (HIGH)
      4. 大股东/董监高减持 (HIGH)
      5. 交易所问询函 / 关注函 / 警示函 (MEDIUM)
      6. 限售股解禁 / 质押风险 (MEDIUM)
  - Gracefully degrades on network timeout without ever crashing CI or mutating the ledger.

Output: `dashboard/data/cn_announcement_radar.json`
"""
from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BJ_TZ = timezone(timedelta(hours=8))
DATA_DIR = ROOT / "dashboard" / "data"
OUT_JSON = DATA_DIR / "cn_announcement_radar.json"

RISK_RULES: Tuple[Tuple[str, str, re.Pattern[str]], ...] = (
    ("立案/处罚", "CRITICAL", re.compile(r"(立案调查|立案告知书|行政处罚|涉嫌违法违规|留置|刑事拘留)")),
    ("ST/退市风险", "CRITICAL", re.compile(r"(退市风险警示|实施其他风险警示|终止上市|股票交易被实施.*ST)")),
    ("业绩预亏/下修", "HIGH", re.compile(r"(业绩预告.*(亏损|预亏|大幅下降)|业绩修正.*下修|商誉减值|大额计提减值)")),
    ("大股东减持", "HIGH", re.compile(r"(减持股份预披露|拟减持|集中竞价减持|大宗交易减持|股东减持计划)")),
    ("监管问询/警示", "MEDIUM", re.compile(r"(问询函|关注函|监管工作函|警示函|通报批评|公开谴责)")),
    ("解禁/质押", "MEDIUM", re.compile(r"(限售股上市流通|首发限售|高比例质押|司法冻结|被动减持)")),
)

DEFAULT_CORE_WATCHLIST = [
    ("600519.SH", "贵州茅台"),
    ("300750.SZ", "宁德时代"),
    ("601318.SH", "中国平安"),
    ("600036.SH", "招商银行"),
    ("601088.SH", "中国神华"),
    ("600900.SH", "长江电力"),
    ("000333.SZ", "美的集团"),
    ("601899.SH", "紫金矿业"),
    ("002594.SZ", "比亚迪"),
    ("688981.SH", "中芯国际"),
]


def classify_announcement_title(title: str) -> Tuple[str, str]:
    """Return (category, severity) if title matches an A-share risk pattern, else ('', '')."""
    t = str(title or "")
    for cat, sev, pat in RISK_RULES:
        if pat.search(t):
            return cat, sev
    return "", ""


def _fetch_stock_notices(code6: str, page_size: int = 8, timeout: float = 5.0) -> List[Dict[str, Any]]:
    params = urllib.parse.urlencode({
        "sr": -1,
        "page_size": page_size,
        "page_index": 1,
        "ann_type": "A",
        "client_source": "web",
        "stock_list": code6,
        "f_node": 0,
        "s_node": 0,
    })
    url = f"https://np-anotice-stock.eastmoney.com/api/security/ann?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://data.eastmoney.com/",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8", errors="replace"))
    return list(((raw.get("data") or {}).get("list")) or [])


def _load_target_stocks() -> Tuple[List[Tuple[str, str, bool]], List[str]]:
    """Load current stock holdings (non-ETF) + core watchlist."""
    seen = set()
    targets: List[Tuple[str, str, bool]] = []
    held_etfs: List[str] = []

    strat_p = DATA_DIR / "a_strategy.json"
    if strat_p.exists():
        try:
            st = json.loads(strat_p.read_text(encoding="utf-8"))
            for p in ((st.get("portfolio") or {}).get("positions") or []):
                t = str(p.get("ticker") or "").upper()
                nm = str(p.get("name") or t)
                if not t:
                    continue
                if t.startswith(("51", "56", "58", "15", "16")):
                    held_etfs.append(f"{t}({nm})")
                    continue
                if t not in seen:
                    seen.add(t)
                    targets.append((t, nm, True))
        except Exception:
            pass

    for t, nm in DEFAULT_CORE_WATCHLIST:
        if t not in seen:
            seen.add(t)
            targets.append((t, nm, False))
    return targets, held_etfs


def run_announcement_radar_cn(max_stocks: int = 12, offline_only: bool = False) -> Dict[str, Any]:
    now = datetime.now(BJ_TZ)
    cutoff = (now - timedelta(days=21)).strftime("%Y-%m-%d")
    targets, held_etfs = _load_target_stocks()
    targets = targets[:max_stocks]

    alerts: List[Dict[str, Any]] = []
    recent_clean: List[Dict[str, Any]] = []
    scanned_ok = 0
    errors = 0

    for ticker, name, is_holding in targets:
        if offline_only:
            break
        code6 = ticker.split(".")[0]
        try:
            rows = _fetch_stock_notices(code6, page_size=8, timeout=4.5)
            scanned_ok += 1
            for r in rows:
                title = str(r.get("title") or "").strip()
                dt = str(r.get("notice_date") or "")[:10]
                if not title or (dt and dt < cutoff):
                    continue
                cat, sev = classify_announcement_title(title)
                art_code = str(r.get("art_code") or "")
                link = f"https://data.eastmoney.com/notices/detail/{code6}/{art_code}.html" if art_code else ""
                item = {
                    "ticker": ticker,
                    "name": name,
                    "is_holding": is_holding,
                    "notice_date": dt,
                    "title": title,
                    "category": cat or "常规公告",
                    "severity": sev or "INFO",
                    "url": link,
                }
                if cat:
                    alerts.append(item)
                elif len(recent_clean) < 12:
                    recent_clean.append(item)
        except Exception:
            errors += 1

    sev_rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "INFO": 3}
    alerts.sort(key=lambda x: (0 if x["is_holding"] else 1, sev_rank.get(x["severity"], 9), x["notice_date"]), reverse=False)

    holding_alerts = [a for a in alerts if a["is_holding"]]
    payload = {
        "schema_version": "cn_announcement_radar.v1",
        "updated_at": now.replace(microsecond=0).isoformat(),
        "source": "东财公告中心(巨潮cninfo源)",
        "lookback_days": 21,
        "stocks_scanned": scanned_ok,
        "fetch_errors": errors,
        "held_etfs_exempt": held_etfs,
        "holding_risk_alerts_count": len(holding_alerts),
        "total_risk_alerts_count": len(alerts),
        "risk_alerts": alerts[:25],
        "recent_normal_notices": recent_clean[:10],
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


def main() -> int:
    res = run_announcement_radar_cn()
    print(f"[CN Announcement Radar] scanned={res['stocks_scanned']}, holding_alerts={res['holding_risk_alerts_count']}, total_alerts={res['total_risk_alerts_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
