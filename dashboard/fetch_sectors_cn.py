#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-key Full A-Share Industry Sector Strength Fetcher (All 31 Shenwan L1 Sectors).

Primary source:
  - EastMoney `ulist.np/get` single-shot request for all 31 Shenwan Level-1 industry boards
    plus CSI 300 (`1.000300`) benchmark — returns 1D / 5D / 10D / 60D / YTD returns,
    main-force net capital flow, internal advance/decline breadth, turnover, market cap,
    and leading stock in ~0.2s with zero API keys.

Fallback source:
  - Sina Finance `newSinaHy.php` (49 industry sectors) when EastMoney is temporarily unreachable.

Never raises on transient network failures; preserves `prev_snapshot` if both live sources fail.
"""
from __future__ import annotations

import json
import math
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

BJ_TZ = timezone(timedelta(hours=8))

# Exact EastMoney BK codes for all 31 official Shenwan Level-1 Industry Sectors (申万一级31行业)
SW31_SPECS: List[Tuple[str, str, str]] = [
    # (em_bk_code, sw_l1_name, macro_group)
    ("BK1201", "电子", "科技TMT"),
    ("BK1207", "计算机", "科技TMT"),
    ("BK1215", "通信", "科技TMT"),
    ("BK0486", "传媒", "科技TMT"),
    ("BK1200", "电力设备", "高端制造"),
    ("BK1205", "机械设备", "高端制造"),
    ("BK1204", "国防军工", "高端制造"),
    ("BK1211", "汽车", "高端制造"),
    ("BK0456", "家用电器", "大消费"),
    ("BK0438", "食品饮料", "大消费"),
    ("BK0433", "农林牧渔", "大消费"),
    ("BK0436", "纺织服饰", "大消费"),
    ("BK1212", "轻工制造", "大消费"),
    ("BK1213", "商贸零售", "大消费"),
    ("BK1214", "社会服务", "大消费"),
    ("BK1035", "美容护理", "大消费"),
    ("BK1216", "医药生物", "医药医疗"),
    ("BK1283", "银行", "金融地产"),
    ("BK1203", "非银金融", "金融地产"),
    ("BK1202", "房地产", "金融地产"),
    ("BK0478", "有色金属", "周期资源"),
    ("BK0437", "煤炭", "周期资源"),
    ("BK0464", "石油石化", "周期资源"),
    ("BK1206", "基础化工", "周期资源"),
    ("BK0479", "钢铁", "周期资源"),
    ("BK1208", "建筑材料", "周期资源"),
    ("BK1209", "建筑装饰", "周期资源"),
    ("BK1210", "交通运输", "公用环保"),
    ("BK0427", "公用事业", "公用环保"),
    ("BK0728", "环保", "公用环保"),
    ("BK1217", "综合", "公用环保"),
]

SW31_BY_CODE: Dict[str, Tuple[str, str]] = {code: (name, grp) for code, name, grp in SW31_SPECS}


def _sf(v) -> Optional[float]:
    if v in (None, "", "-"):
        return None
    try:
        fv = float(v)
        return fv if math.isfinite(fv) else None
    except Exception:
        return None


def _http_get(url: str, headers: dict, enc: str = "utf-8", timeout: int = 12) -> str:
    """Try direct connection first (avoids local proxy 502s on domestic endpoints), fallback to default opener."""
    last_err: Optional[Exception] = None
    for use_direct in (True, False):
        try:
            req = urllib.request.Request(url, headers=headers)
            if use_direct:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=timeout) as r:
                    return r.read().decode(enc, errors="ignore")
            else:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return r.read().decode(enc, errors="ignore")
        except Exception as e:
            last_err = e
    raise last_err if last_err else RuntimeError("HTTP GET failed")


def _rank_scores(items: List[dict]) -> None:
    """Attach cross-sectional Composite Strength Score (0..100) and Chinese tier label in-place."""
    if not items:
        return
    weights = [
        ("chg_1d", 0.20),
        ("chg_5d", 0.25),
        ("chg_10d", 0.20),
        ("chg_60d", 0.20),
        ("chg_ytd", 0.15),
    ]
    n = len(items)
    pct_maps: Dict[str, Dict[int, float]] = {}
    for key, _ in weights:
        vals = [(i, items[i].get(key)) for i in range(n) if items[i].get(key) is not None]
        if len(vals) < 2:
            continue
        vals.sort(key=lambda x: float(x[1]))
        denom = max(1, len(vals) - 1)
        pct_maps[key] = {idx: (rank / denom) * 100.0 for rank, (idx, _) in enumerate(vals)}

    for i, it in enumerate(items):
        num = 0.0
        den = 0.0
        for key, w in weights:
            pm = pct_maps.get(key)
            if pm is not None and i in pm:
                num += pm[i] * w
                den += w
        sc = round(num / den, 1) if den > 0 else 50.0
        it["strength_score"] = sc
        if sc >= 75.0:
            it["strength_tier"] = "强势主线"
        elif sc >= 55.0:
            it["strength_tier"] = "偏强活跃"
        elif sc >= 40.0:
            it["strength_tier"] = "中性震荡"
        elif sc >= 25.0:
            it["strength_tier"] = "偏弱调整"
        else:
            it["strength_tier"] = "弱势承压"


def _fetch_eastmoney_sw31() -> Optional[dict]:
    secids = ",".join(["1.000300"] + [f"90.{code}" for code, _, _ in SW31_SPECS])
    url = (
        "https://push2.eastmoney.com/api/qt/ulist.np/get"
        f"?fltt=2&secids={secids}"
        "&fields=f12,f14,f2,f3,f4,f8,f20,f24,f25,f62,f104,f105,f109,f128,f136,f160"
    )
    txt = _http_get(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://quote.eastmoney.com/",
        },
        enc="utf-8",
        timeout=12,
    )
    raw = json.loads(txt)
    diff = (raw.get("data") or {}).get("diff") or []
    if len(diff) < 20:
        return None

    bench = {"code": "000300", "name": "沪深300", "chg_1d": 0.0, "chg_5d": 0.0, "chg_10d": 0.0, "chg_60d": 0.0, "chg_ytd": 0.0}
    sectors: List[dict] = []
    for row in diff:
        code = str(row.get("f12") or "")
        if code == "000300":
            bench = {
                "code": "000300",
                "name": "沪深300",
                "price": _sf(row.get("f2")),
                "chg_1d": _sf(row.get("f3")),
                "chg_5d": _sf(row.get("f109")),
                "chg_10d": _sf(row.get("f160")),
                "chg_60d": _sf(row.get("f24")),
                "chg_ytd": _sf(row.get("f25")),
            }
            continue
        if code not in SW31_BY_CODE:
            continue
        sw_name, group = SW31_BY_CODE[code]
        up_c = int(_sf(row.get("f104")) or 0)
        dn_c = int(_sf(row.get("f105")) or 0)
        tot_c = up_c + dn_c
        breadth = round((up_c / tot_c) * 100.0, 1) if tot_c > 0 else None
        flow_raw = _sf(row.get("f62"))
        cap_raw = _sf(row.get("f20"))
        sectors.append({
            "code": code,
            "name": sw_name,
            "group": group,
            "price": round(_sf(row.get("f2")), 2) if _sf(row.get("f2")) is not None else None,
            "chg_1d": round(_sf(row.get("f3")), 2) if _sf(row.get("f3")) is not None else None,
            "chg_5d": round(_sf(row.get("f109")), 2) if _sf(row.get("f109")) is not None else None,
            "chg_10d": round(_sf(row.get("f160")), 2) if _sf(row.get("f160")) is not None else None,
            "chg_60d": round(_sf(row.get("f24")), 2) if _sf(row.get("f24")) is not None else None,
            "chg_ytd": round(_sf(row.get("f25")), 2) if _sf(row.get("f25")) is not None else None,
            "turnover_pct": round(_sf(row.get("f8")), 2) if _sf(row.get("f8")) is not None else None,
            "cap_yi": round(cap_raw / 1e8, 0) if cap_raw is not None else None,
            "main_flow_yi": round(flow_raw / 1e8, 2) if flow_raw is not None else None,
            "up_count": up_c,
            "down_count": dn_c,
            "breadth_pct": breadth,
            "leader_name": str(row.get("f128") or "").strip() or None,
            "leader_chg": round(_sf(row.get("f136")), 2) if _sf(row.get("f136")) is not None else None,
        })

    if not sectors:
        return None

    b60 = bench.get("chg_60d")
    bytd = bench.get("chg_ytd")
    for s in sectors:
        s["rs_60d"] = round(s["chg_60d"] - b60, 2) if (s.get("chg_60d") is not None and b60 is not None) else None
        s["rs_ytd"] = round(s["chg_ytd"] - bytd, 2) if (s.get("chg_ytd") is not None and bytd is not None) else None

    _rank_scores(sectors)
    sectors.sort(key=lambda x: (x.get("chg_1d") if x.get("chg_1d") is not None else -999.0), reverse=True)
    return _pack_payload(sectors, bench, source="东财申万一级31行业")


def _fetch_sina_sectors() -> Optional[dict]:
    url = "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"
    txt = _http_get(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"},
        enc="gbk",
        timeout=12,
    )
    m = re.search(r"=\s*(\{.*\})", txt)
    if not m:
        return None
    raw = json.loads(m.group(1))
    sectors: List[dict] = []
    for code, line in raw.items():
        parts = str(line).split(",")
        if len(parts) < 13:
            continue
        chg_1d = _sf(parts[5])
        lead_chg = _sf(parts[9])
        sectors.append({
            "code": code,
            "name": parts[1].strip(),
            "group": "新浪行业",
            "price": round(_sf(parts[3]), 2) if _sf(parts[3]) is not None else None,
            "chg_1d": round(chg_1d, 2) if chg_1d is not None else None,
            "chg_5d": None,
            "chg_10d": None,
            "chg_60d": None,
            "chg_ytd": None,
            "rs_60d": None,
            "rs_ytd": None,
            "turnover_pct": None,
            "cap_yi": None,
            "main_flow_yi": None,
            "up_count": None,
            "down_count": None,
            "breadth_pct": None,
            "leader_name": parts[12].strip() or None,
            "leader_chg": round(lead_chg, 2) if lead_chg is not None else None,
        })
    if not sectors:
        return None
    _rank_scores(sectors)
    sectors.sort(key=lambda x: (x.get("chg_1d") if x.get("chg_1d") is not None else -999.0), reverse=True)
    return _pack_payload(sectors, {"code": "000300", "name": "沪深300"}, source="新浪财经全行业(备源)")


def _pack_payload(sectors: List[dict], bench: dict, source: str) -> dict:
    up_sec = sum(1 for s in sectors if (s.get("chg_1d") or 0.0) > 0)
    dn_sec = sum(1 for s in sectors if (s.get("chg_1d") or 0.0) < 0)
    flat_sec = len(sectors) - up_sec - dn_sec
    by_1d = sorted(sectors, key=lambda x: (x.get("chg_1d") if x.get("chg_1d") is not None else -999.0), reverse=True)
    by_flow = sorted(
        [s for s in sectors if s.get("main_flow_yi") is not None],
        key=lambda x: float(x["main_flow_yi"]),
        reverse=True,
    )
    return {
        "source": source,
        "updated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "total": len(sectors),
        "up_sectors": up_sec,
        "down_sectors": dn_sec,
        "flat_sectors": flat_sec,
        "benchmark": bench,
        "top_1d": [{"name": s["name"], "chg_1d": s["chg_1d"]} for s in by_1d[:3]],
        "bottom_1d": [{"name": s["name"], "chg_1d": s["chg_1d"]} for s in by_1d[-3:][::-1]],
        "top_flow": [{"name": s["name"], "main_flow_yi": s["main_flow_yi"]} for s in by_flow[:3]],
        "sectors": sectors,
    }


def fetch_all_sectors_strength(prev_snapshot: Optional[dict] = None) -> dict:
    """Fetch live strength for all 31 Shenwan L1 sectors (EastMoney primary -> Sina fallback -> prev cache)."""
    for fn in (_fetch_eastmoney_sw31, _fetch_sina_sectors):
        try:
            res = fn()
            if res and res.get("sectors"):
                return res
        except Exception:
            continue
    return prev_snapshot if isinstance(prev_snapshot, dict) else {}


if __name__ == "__main__":
    out = fetch_all_sectors_strength()
    print(
        f"[Sectors] source={out.get('source')} total={out.get('total')} "
        f"up/dn={out.get('up_sectors')}/{out.get('down_sectors')} "
        f"top={out.get('top_1d')} bottom={out.get('bottom_1d')}"
    )
