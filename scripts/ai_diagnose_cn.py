#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backend DeepSeek AI Brain Single-Security & Core-Watchlist Diagnostic Engine (`ai_diagnose_cn.py`).

Strictly uses the repository's locked `DEEPSEEK_API_KEY` (via `deepseek_client.py` / GitHub Secrets).
Never exposes any API key to public HTML/JS.

Usage:
  python scripts/ai_diagnose_cn.py --ticker 600519
  python scripts/ai_diagnose_cn.py --ticker 512890.SH
  python scripts/ai_diagnose_cn.py --warm-core   # Warms active holdings + core ETFs/stocks + Tab 5 screener Top 6
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import deepseek_client as ds
from scripts.cninfo_announcement_radar_cn import classify_announcement_title

BJ_TZ = timezone(timedelta(hours=8))
DATA_DIR = ROOT / "dashboard" / "data"
CACHE_JSON = DATA_DIR / "ai_diagnose_cache_cn.json"

CORE_WARM_LIST = [
    "512890.SH", "518880.SH", "511260.SH", "511090.SH", "510300.SH",
    "600519.SH", "300750.SZ", "002594.SZ", "688981.SH",
]

SYS_PROMPT = (
    "你是拥有20年A股实战经验的顶级本土投资总监（严禁照搬美股买宽基死拿躺赢逻辑）。"
    "你深谙A股政策市、周期顶低PE陷阱、T+1量化收割追高、高位天量换手派发、巨潮公告雷区，"
    "以及“跑输红利低波(512890)/十年国债(511260)的标的只做波段不死拿”原则。"
    "请严格只输出一个合法JSON对象，字段："
    "verdict(强烈推荐|偏多推荐|轻仓波段|观望等待|坚决回避), confidence(0-1), max_position_pct(0-35整数), "
    "vs_dividend_bond_verdict, executive_summary(<=100字), entry_zone, hard_stop_loss, take_profit_zone, "
    "holding_style, calibrated_probabilities:{short_5d_up_pct,medium_20d_up_pct,medlong_60d_up_pct,long_120d_up_pct}, "
    "bull_policy_view(<=80字), chip_trading_view(<=80字), bear_devil_advocate(<=80字), top_3_pitfalls(3条数组)。"
)


def normalize_ts_code(raw: str) -> str:
    s = str(raw or "").strip().upper()
    m = re.match(r"^(\d{6})(?:\.(SH|SZ|BJ))?$", s)
    if not m:
        raise ValueError(f"无效 A 股/ETF 代码: {raw}（示例: 600519.SH 或 512890）")
    code, exch = m.group(1), m.group(2)
    if not exch:
        if code.startswith(("6", "5", "900")):
            exch = "SH"
        elif code.startswith(("8", "4", "920")):
            exch = "BJ"
        else:
            exch = "SZ"
    return f"{code}.{exch}"


def _to_secid(ts_code: str) -> str:
    code, exch = ts_code.upper().split(".")
    return f"{'1' if exch == 'SH' else '0'}.{code}"


def _http_json(url: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def _collect_warm_targets() -> List[str]:
    seen = set()
    out: List[str] = []

    def add(t: str) -> None:
        try:
            nt = normalize_ts_code(t)
        except Exception:
            return
        if nt not in seen:
            seen.add(nt)
            out.append(nt)

    # 1. Current live holdings from a_strategy.json
    sp = DATA_DIR / "a_strategy.json"
    if sp.exists():
        try:
            st = json.loads(sp.read_text(encoding="utf-8"))
            for p in ((st.get("portfolio") or {}).get("positions") or []):
                add(str(p.get("ticker") or ""))
        except Exception:
            pass

    # 2. Core ETFs & representative stocks
    for tk in CORE_WARM_LIST:
        add(tk)

    # 3. Top 6 daily picks from wijouyang-lab/stock screener (if reachable)
    try:
        scr = _http_json("https://wijouyang-lab.github.io/stock/api/all.json", timeout=6.0)
        rk = scr.get("ranking") or {}
        cols = rk.get("columns") or []
        if "代码" in cols:
            ic = cols.index("代码")
            for row in (rk.get("rows") or [])[:6]:
                add(str(row[ic]))
    except Exception:
        pass
    return out


def _fetch_dossier(ts_code: str) -> Tuple[str, str]:
    secid = _to_secid(ts_code)
    code6 = ts_code.split(".")[0]
    q_url = (
        f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}"
        "&ut=fa5fd1943c7b386f172d6893dbfba10b&fltt=2&invt=2"
        "&fields=f43,f50,f57,f58,f60,f116,f127,f164,f167,f168,f170,f173,f184,f185,f186"
    )
    qd = (_http_json(q_url).get("data")) or {}
    name = str(qd.get("f58") or ts_code)
    price = float(qd.get("f43") or qd.get("f60") or 0)

    k_url = (
        f"https://push2his.eastmoney.com/api/qt/stock/kline/get?secid={secid}"
        "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
        "&klt=101&fqt=1&end=20500101&lmt=1500"
    )
    kl = ((_http_json(k_url).get("data") or {}).get("klines")) or []
    closes = [float(x.split(",")[2]) for x in kl if len(x.split(",")) > 4]
    if len(closes) < 30:
        raise ValueError(f"K线不足: {ts_code}")

    last = closes[-1]
    ma20 = sum(closes[-20:]) / 20
    ma250 = sum(closes[-250:]) / min(250, len(closes))
    rets = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]
    mean = sum(rets) / len(rets)
    vol = math.sqrt(sum((x - mean) ** 2 for x in rets) / max(1, len(rets) - 1) * 252)
    sharpe = (mean * 252 - 0.018) / vol if vol > 1e-6 else 0.0
    peak, mdd = -1e9, 0.0
    for c in closes:
        peak = max(peak, c)
        mdd = min(mdd, (c / peak - 1.0) * 100.0)
    hist_pct = sum(1 for c in closes if c <= last) / len(closes) * 100.0
    ret60 = (last / closes[-61] - 1.0) * 100.0 if len(closes) > 61 else 0.0
    ret250 = (last / closes[-251] - 1.0) * 100.0 if len(closes) > 251 else 0.0

    mines: List[str] = []
    is_etf = code6.startswith(("51", "56", "58", "15", "16"))
    if not is_etf:
        try:
            a_url = f"https://np-anotice-stock.eastmoney.com/api/security/ann?sr=-1&page_size=12&page_index=1&ann_type=A&client_source=web&stock_list={code6}&f_node=0&s_node=0"
            for r in ((_http_json(a_url, timeout=5.0).get("data") or {}).get("list")) or []:
                t = str(r.get("title") or "")
                cat, sev = classify_announcement_title(t)
                if cat:
                    mines.append(f"[{sev}/{cat}] {str(r.get('notice_date') or '')[:10]} {t}")
        except Exception:
            pass

    macro_p = DATA_DIR / "macro_cn.json"
    erp = None
    if macro_p.exists():
        try:
            erp = (json.loads(macro_p.read_text(encoding="utf-8")).get("valuation_erp") or {}).get("csi300_erp_pct")
        except Exception:
            pass

    dossier = (
        f"标的：{ts_code} {name}（{'场内ETF' if is_etf else 'A股个股'}），近{len(closes)}个交易日前复权数据：\n"
        f"- 现价 ¥{price}（今日 {qd.get('f170')}%），换手 {qd.get('f168')}%，量比 {qd.get('f50')}，行业 {qd.get('f127')}\n"
        f"- 估值/财务：PE(TTM) {qd.get('f164')}，PB {qd.get('f167')}，ROE {qd.get('f173')}%，毛利率 {qd.get('f186')}%，营收同比 {qd.get('f184')}%，净利同比 {qd.get('f185')}%\n"
        f"- 跨牛熊特征：历史价格分位 {hist_pct:.0f}%，距MA20 {(last/ma20-1)*100:+.1f}%，年线MA250 ¥{ma250:.2f}（{'站上' if last > ma250 else '跌破'}），"
        f"60D涨跌 {ret60:+.1f}%，近1年涨跌 {ret250:+.1f}%，全区间夏普 {sharpe:.2f}，年化波动 {vol*100:.1f}%，最大回撤 {mdd:.1f}%\n"
        f"- 宏观沪深300 ERP：+{erp}%；近90日公告排雷：{'; '.join(mines[:3]) if mines else '无立案/ST/预亏/减持雷'}"
    )
    return name, dossier


def diagnose_one(ts_code: str) -> Optional[Dict[str, Any]]:
    resolved = ds.resolve_deepseek_config()
    if not resolved:
        return None
    _, _, model = resolved
    nt = normalize_ts_code(ts_code)
    name, dossier = _fetch_dossier(nt)
    out = ds.chat_json(SYS_PROMPT, dossier, temperature=0.25, max_tokens=1100, timeout=30)
    if not isinstance(out, dict):
        return None
    return {
        "ticker": nt,
        "name": name,
        "model": model,
        "updated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "verdict_json": out,
    }


def load_cache() -> Dict[str, Any]:
    if CACHE_JSON.exists():
        try:
            d = json.loads(CACHE_JSON.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("items"), dict):
                return d
        except Exception:
            pass
    return {"schema_version": "cn_ai_diagnose_cache.v1", "updated_at": None, "items": {}}


def save_cache(cache: Dict[str, Any]) -> None:
    cache["updated_at"] = datetime.now(BJ_TZ).replace(microsecond=0).isoformat()
    CACHE_JSON.parent.mkdir(parents=True, exist_ok=True)
    CACHE_JSON.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="DeepSeek A-Share Native Diagnostic CLI & Cache Warmer")
    ap.add_argument("--ticker", type=str, default="", help="Single ticker e.g. 600519 or 600519.SH")
    ap.add_argument("--warm-core", action="store_true", help="Pre-warm holdings + core ETFs/stocks + screener Top 6")
    args = ap.parse_args()

    if not ds.resolve_deepseek_config():
        cache = load_cache()
        save_cache(cache)
        print("[AI Diagnose CN] DEEPSEEK_API_KEY not set in env; initialized empty cache cleanly.")
        return 0

    cache = load_cache()
    targets = [normalize_ts_code(args.ticker)] if args.ticker.strip() else (_collect_warm_targets() if args.warm_core else [])
    ok_cnt = 0
    for tk in targets:
        try:
            res = diagnose_one(tk)
            if res:
                cache["items"][tk] = res
                ok_cnt += 1
                print(f"  [OK] {tk} {res['name']} -> {res['verdict_json'].get('verdict')}")
        except Exception as exc:
            print(f"  [WARN] {tk}: {exc}")
    save_cache(cache)
    print(f"[AI Diagnose CN] updated {ok_cnt}/{len(targets)} items -> {CACHE_JSON.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
