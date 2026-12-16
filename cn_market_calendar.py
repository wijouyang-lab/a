# -*- coding: utf-8 -*-
"""A-share (SSE / SZSE) trading calendar utility.

Strictly causal calendar helper:
- Primary: Tushare trade_cal cached in data/cn_trade_cal.csv (auto-updated by quant_price_cn.py).
- Fallback: Deterministic weekday + major China statutory holiday table (2024-2027).
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Set

ROOT = Path(__file__).resolve().parent
CAL_CACHE = ROOT / "data" / "cn_trade_cal.csv"
BJ_TZ = timezone(timedelta(hours=8))

# Fallback China A-share closed weekdays (statutory holidays 2025-2027) when trade_cal cache is unavailable.
_FALLBACK_HOLIDAYS: Set[str] = {
    # 2025
    "2025-01-01",
    "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31", "2025-02-03", "2025-02-04",
    "2025-04-04", "2025-05-01", "2025-05-02", "2025-05-05",
    "2025-06-02", "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-06", "2025-10-07", "2025-10-08",
    # 2026
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
    "2026-04-06", "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19", "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
    # 2027
    "2027-01-01",
    "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-02-11",
    "2027-04-05", "2027-05-03", "2027-05-04", "2027-05-05",
    "2027-06-09", "2027-09-15",
    "2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06", "2027-10-07",
}

_OPEN_SET_CACHE: Optional[Set[str]] = None
_OPEN_LIST_CACHE: Optional[List[str]] = None


def now_bj() -> datetime:
    return datetime.now(BJ_TZ)


def today_bj_str() -> str:
    return now_bj().strftime("%Y-%m-%d")


def _norm_date(d: str | date | datetime) -> str:
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, date):
        return d.isoformat()
    s = str(d).strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


def load_open_dates(cal_path: Path = CAL_CACHE) -> Set[str]:
    global _OPEN_SET_CACHE, _OPEN_LIST_CACHE
    if _OPEN_SET_CACHE is not None and cal_path == CAL_CACHE:
        return _OPEN_SET_CACHE
    out: Set[str] = set()
    if cal_path.exists():
        try:
            with cal_path.open("r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    d = _norm_date(row.get("cal_date") or row.get("date") or "")
                    is_open = str(row.get("is_open", "1")).strip()
                    if d and is_open in ("1", "true", "True"):
                        out.add(d)
        except Exception:
            out = set()
    if cal_path == CAL_CACHE and out:
        _OPEN_SET_CACHE = out
        _OPEN_LIST_CACHE = sorted(out)
    return out


def save_open_dates(dates: Iterable[str], cal_path: Path = CAL_CACHE) -> None:
    global _OPEN_SET_CACHE, _OPEN_LIST_CACHE
    normed = sorted({_norm_date(d) for d in dates if d})
    cal_path.parent.mkdir(parents=True, exist_ok=True)
    with cal_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cal_date", "is_open"])
        for d in normed:
            w.writerow([d, 1])
    if cal_path == CAL_CACHE:
        _OPEN_SET_CACHE = set(normed)
        _OPEN_LIST_CACHE = normed


def is_trading_day(d: str | date | datetime, cal_path: Path = CAL_CACHE) -> bool:
    ds = _norm_date(d)
    open_dates = load_open_dates(cal_path)
    if open_dates:
        # Use cache if within its covered date span
        min_d = _OPEN_LIST_CACHE[0] if (_OPEN_LIST_CACHE and cal_path == CAL_CACHE) else min(open_dates)
        max_d = _OPEN_LIST_CACHE[-1] if (_OPEN_LIST_CACHE and cal_path == CAL_CACHE) else max(open_dates)
        if min_d <= ds <= max_d:
            return ds in open_dates
    dt = date.fromisoformat(ds)
    if dt.weekday() >= 5:
        return False
    return ds not in _FALLBACK_HOLIDAYS


def next_trading_day(d: str | date | datetime, cal_path: Path = CAL_CACHE) -> str:
    dt = date.fromisoformat(_norm_date(d)) + timedelta(days=1)
    for _ in range(30):
        ds = dt.isoformat()
        if is_trading_day(ds, cal_path):
            return ds
        dt += timedelta(days=1)
    return dt.isoformat()


def prev_trading_day(d: str | date | datetime, cal_path: Path = CAL_CACHE) -> str:
    dt = date.fromisoformat(_norm_date(d)) - timedelta(days=1)
    for _ in range(30):
        ds = dt.isoformat()
        if is_trading_day(ds, cal_path):
            return ds
        dt -= timedelta(days=1)
    return dt.isoformat()


def is_month_end_session(d: str | date | datetime, cal_path: Path = CAL_CACHE) -> bool:
    """True if d is the last A-share trading session of its calendar month."""
    ds = _norm_date(d)
    if not is_trading_day(ds, cal_path):
        return False
    nxt = next_trading_day(ds, cal_path)
    return nxt[:7] != ds[:7]


def trading_days_between(start: str | date, end: str | date, cal_path: Path = CAL_CACHE) -> List[str]:
    s = date.fromisoformat(_norm_date(start))
    e = date.fromisoformat(_norm_date(end))
    out: List[str] = []
    cur = s
    while cur <= e:
        ds = cur.isoformat()
        if is_trading_day(ds, cal_path):
            out.append(ds)
        cur += timedelta(days=1)
    return out
