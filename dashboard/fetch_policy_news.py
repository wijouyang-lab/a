#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A-Share Policy & Financial News Fetcher + Policy Pulse Scoring Engine.

Zero mandatory API keys!
- Free public sources:
  1. 财联社电报 (CLS Telegraph API — ultra-fast China policy & A-share wire)
  2. 东方财富宏观/财经快讯 (EastMoney fast news JSON feed)
  3. 中国政府网 / 国务院最新政策文件 (gov.cn public policy feed)
  4. 持仓个股联动新闻 (EastMoney stock news search API)
- Deterministic Policy Scoring Engine (always active, causal, zero-API-key fallback):
  - Classifies authority level: S级·重磅定调 (政治局/国务院/央行/财政部/证监会) / A级·部委政策 / B级·行业催化
  - Computes Policy Pulse Score (0..100, 50=neutral, >65=宽松刺激, <35=监管收紧/利空冲击)
  - Maps policy catalysts to the 10 canonical A-share policy themes (半导体科技, AI算力通信, etc.)
- Optional AI Enhancement (reuses existing CLAWSOCKET_API_KEY + CLAWSOCKET_BASE_URL,
  locked to deepseek-flash with CLAWSOCKET_AUTO_FALLBACK="0"):
  - Generates concise Chinese executive summary + sector mapping; fails closed to deterministic rules.

Writes:
  - dashboard/data/policy_news.json   (Frontend Tab 4: 政策与新闻)
  - dashboard/data/policy_signal.json (Causal policy pulse + sector tilt vector for A16_POLICY_THERM)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import a_universe as au

DATA_DIR = REPO_ROOT / "dashboard" / "data"
NEWS_OUT = DATA_DIR / "policy_news.json"
SIGNAL_OUT = DATA_DIR / "policy_signal.json"
POSITIONS_FILE = REPO_ROOT / "a_ledger_positions.csv"
BJ_TZ = timezone(timedelta(hours=8))

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}

# Authority / Official institution keywords
S_LEVEL_AUTHORITIES = [
    "政治局", "中央经济工作会议", "中央金融工作会议", "国务院常务会议", "国常会",
    "国务院", "中共中央", "全国人大", "央行", "人民银行", "证监会", "财政部",
    "国家发改委", "发改委", "金融监管总局", "外汇局", "汇金", "平准基金", "国新办",
]
A_LEVEL_AUTHORITIES = [
    "工信部", "商务部", "科技部", "国资委", "住建部", "能源局", "医保局", "药监局",
    "上交所", "深交所", "北交所", "中金所", "中证登", "基金业协会", "银行业协会",
    "外交部", "海关总署", "国家统计局", "两会", "政府工作报告",
]

# Macro Policy Stance Keywords: (keyword, weight)
BULLISH_POLICY_KW: List[Tuple[str, float]] = [
    ("降准", 10.0), ("降息", 10.0), ("下调LPR", 9.0), ("LPR下调", 9.0),
    ("超长期特别国债", 9.0), ("财政扩张", 8.0), ("更加积极的财政", 9.0),
    ("适度宽松", 10.0), ("平准基金", 11.0), ("汇金增持", 10.0), ("增持ETF", 9.0),
    ("活跃资本市场", 8.0), ("提振投资者信心", 8.0), ("中长期资金入市", 9.0),
    ("互换便利", 8.0), ("回购增持再贷款", 8.0), ("市值管理", 6.0),
    ("以旧换新", 6.5), ("促消费", 6.0), ("扩大内需", 6.5), ("化债", 7.0),
    ("专项债", 5.5), ("新质生产力", 5.5), ("自主可控", 5.5), ("国产替代", 5.5),
    ("反内卷", 5.0), ("设备更新", 5.0), ("降印花税", 12.0), ("优化IPO", 5.0),
    ("支持并购重组", 6.5), ("流动性充裕", 6.0), ("净投放", 4.0), ("鼓励分红", 5.0),
    ("稳定股市", 9.0), ("稳楼市", 6.0), ("稳增长", 5.5),
]

BEARISH_POLICY_KW: List[Tuple[str, float]] = [
    ("加征关税", -8.5), ("出口管制", -7.5), ("实体清单", -7.5), ("制裁", -6.5),
    ("严查违规", -4.5), ("立案调查", -4.0), ("退市风险", -4.5), ("监管问询", -3.0),
    ("窗口指导降温", -8.0), ("收紧流动性", -8.5), ("净回笼", -3.0), ("加息", -9.0),
    ("提高准备金", -9.0), ("严控杠杆", -7.0), ("收紧两融", -7.5), ("大额减持", -4.5),
    ("行业整顿", -6.5), ("反垄断处罚", -5.5), ("集采大幅降价", -5.5), ("停牌核查", -4.5),
    ("地产违约", -6.5), ("下调评级", -5.0), ("IPO加速", -4.5), ("严厉打击炒作", -6.0),
]

# Policy Theme Sector Keyword Mapping -> 10 canonical themes in a_universe.py
THEME_KEYWORDS: Dict[str, List[str]] = {
    "半导体科技": [
        "半导体", "芯片", "光刻机", "晶圆", "集成电路", "大基金", "存储芯片",
        "先进制程", "自主可控", "国产替代", "EDA", "半导体设备", "封测",
    ],
    "AI算力通信": [
        "人工智能", "AI", "算力", "大模型", "数据中心", "光模块", "CPO",
        "东数西算", "6G", "5G-A", "卫星互联网", "数字经济", "低空经济", "人形机器人",
    ],
    "军工国防": [
        "军工", "国防", "航空航天", "商业航天", "大飞机", "军费", "舰船", "无人机", "低空",
    ],
    "医药创新": [
        "创新药", "医保", "集采", "生物医药", "医疗器械", "商保", "药监局", "脑机接口", "中药",
    ],
    "资本市场金融": [
        "券商", "证券", "资本市场", "并购重组", "险资", "保险", "中长期资金", "公募", "互换便利", "两融", "T+0",
    ],
    "高股息中特估": [
        "国企改革", "央企", "中特估", "市值管理", "分红", "高股息", "银行", "电力", "核电", "水电", "化债",
    ],
    "扩内需消费": [
        "促消费", "以旧换新", "消费券", "家电", "新能源汽车", "汽车", "白酒", "免税", "文旅", "生育补贴", "内需",
    ],
    "新能源双碳": [
        "新能源", "光伏", "锂电", "固态电池", "储能", "风电", "特高压", "电网", "碳达峰", "反内卷", "氢能",
    ],
    "能源安全红利": [
        "煤炭", "原油", "石油", "天然气", "能源安全", "油气", "煤电", "OPEC",
    ],
    "顺周期资源": [
        "黄金", "有色", "铜", "铝", "稀土", "锂矿", "小金属", "钢铁", "化工", "供给侧", "大宗商品",
    ],
}


def _get_json(url: str, timeout: int = 12, headers: Optional[dict] = None) -> Optional[object]:
    hdrs = dict(UA)
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return None


def _get_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _strip_html(s: str) -> str:
    txt = re.sub(r"<[^>]+>", "", str(s or ""))
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def fetch_cls_telegraph(limit: int = 50) -> List[dict]:
    """Fetch real-time 财联社电报 (CLS Telegraph) — best free A-share & policy wire."""
    url = (
        f"https://www.cls.cn/nodeapi/updateTelegraphList"
        f"?app=CailianpressWeb&os=web&sv=7.7.5&rn={limit}"
    )
    obj = _get_json(url, headers={"Referer": "https://www.cls.cn/telegraph"})
    rolls = ((obj or {}).get("data") or {}).get("roll_data") or []
    items: List[dict] = []
    for r in rolls:
        if not isinstance(r, dict):
            continue
        title = _strip_html(r.get("title") or "")
        content = _strip_html(r.get("content") or r.get("brief") or "")
        if not title and content:
            m = re.match(r"^【([^】]{4,80})】", content)
            title = m.group(1) if m else content[:60]
        if not title:
            continue
        ctime = r.get("ctime")
        ts_iso = (
            datetime.fromtimestamp(int(ctime), tz=BJ_TZ).isoformat()
            if ctime else datetime.now(BJ_TZ).isoformat()
        )
        level_raw = str(r.get("level") or "").upper()
        items.append({
            "headline": title,
            "summary": content[:260],
            "source": "财联社电报",
            "url": r.get("shareurl") or f"https://www.cls.cn/detail/{r.get('id', '')}",
            "published_at": ts_iso,
            "raw_importance": "high" if level_raw in ("A", "B") else "normal",
        })
    return items


def fetch_eastmoney_fastnews(limit: int = 40, column: str = "102", label: str = "东方财富快讯") -> List[dict]:
    """Fetch EastMoney 7x24 finance & policy news (101=宏观, 102=焦点, 103=A股)."""
    url = (
        "https://np-listapi.eastmoney.com/comm/web/getFastNewsList"
        f"?client=web&biz=web_724&fastColumn={column}&sortEnd=&pageSize={limit}&req_trace={int(time.time())}"
    )
    obj = _get_json(url, headers={"Referer": "https://kuaixun.eastmoney.com/"})
    rows = ((obj or {}).get("data") or {}).get("fastNewsList") or []
    items: List[dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        title = _strip_html(r.get("title") or "")
        summary = _strip_html(r.get("summary") or "")
        if not title:
            continue
        pub = str(r.get("showTime") or "").strip()
        if pub and len(pub) >= 16:
            ts_iso = pub.replace(" ", "T") + "+08:00"
        else:
            ts_iso = datetime.now(BJ_TZ).isoformat()
        code = str(r.get("code") or "")
        items.append({
            "headline": title,
            "summary": summary[:260],
            "source": label,
            "url": f"https://finance.eastmoney.com/a/{code}.html" if code else "https://kuaixun.eastmoney.com/",
            "published_at": ts_iso,
            "raw_importance": "high" if column == "101" else "normal",
        })
    return items


def fetch_eastmoney_policy_articles(limit: int = 20) -> List[dict]:
    """Fetch latest China central policy / ministry articles via EastMoney CMS search."""
    items: List[dict] = []
    for kw in ("国务院 央行 财政部 政策", "证监会 发改委 资本市场"):
        param = json.dumps({
            "uid": "",
            "keyword": kw,
            "type": ["cmsArticleWebOld"],
            "client": "web",
            "clientType": "web",
            "clientVersion": "curr",
            "param": {
                "cmsArticleWebOld": {
                    "searchScope": "default",
                    "sort": "time",
                    "pageIndex": 1,
                    "pageSize": limit // 2,
                    "preTag": "",
                    "postTag": "",
                }
            },
        }, ensure_ascii=False)
        url = "https://search-api-web.eastmoney.com/search/jsonp?cb=j&param=" + urllib.parse.quote(param)
        raw = _get_text(url, timeout=10)
        if not raw or "(" not in raw:
            continue
        try:
            obj = json.loads(raw[raw.find("(") + 1 : raw.rfind(")")])
            rows = ((obj.get("result") or {}).get("cmsArticleWebOld") or [])
        except Exception:
            continue
        for r in rows:
            title = _strip_html(r.get("title") or "")
            if not title:
                continue
            pub = str(r.get("date") or "").strip()
            ts_iso = pub.replace(" ", "T") + "+08:00" if len(pub) >= 16 else datetime.now(BJ_TZ).isoformat()
            items.append({
                "headline": title,
                "summary": _strip_html(r.get("content") or "")[:260],
                "source": str(r.get("mediaName") or "政策要闻"),
                "url": str(r.get("url") or "https://finance.eastmoney.com/"),
                "published_at": ts_iso,
                "raw_importance": "high",
            })
    return items


def fetch_gov_cn_policies(limit: int = 20) -> List[dict]:
    """Fetch latest State Council / Central Government policies from gov.cn public JSON."""
    urls = [
        "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json",
        "https://www.gov.cn/pushinfo/v150203/pushinfo.jsonp",
    ]
    items: List[dict] = []
    for u in urls:
        raw = _get_text(u, timeout=10)
        if not raw:
            continue
        raw_clean = raw.strip()
        if raw_clean.startswith("pushInfoJsonpCallBack(") and raw_clean.endswith(")"):
            raw_clean = raw_clean[len("pushInfoJsonpCallBack("):-1]
        try:
            arr = json.loads(raw_clean)
        except Exception:
            continue
        if not isinstance(arr, list):
            continue
        for r in arr[:limit]:
            if not isinstance(r, dict):
                continue
            title = _strip_html(r.get("TITLE") or r.get("title") or "")
            link = str(r.get("URL") or r.get("link") or "").strip()
            pub = str(r.get("DOCRELPUBTIME") or r.get("pubDate") or "").strip()
            if not title:
                continue
            if link and link.startswith("//"):
                link = "https:" + link
            ts_iso = f"{pub[:10]}T09:00:00+08:00" if len(pub) >= 10 else datetime.now(BJ_TZ).isoformat()
            items.append({
                "headline": title,
                "summary": title,
                "source": "中国政府网·国务院",
                "url": link or "https://www.gov.cn/zhengce/zuixin/",
                "published_at": ts_iso,
                "raw_importance": "high",
            })
        if items:
            break
    return items


def fetch_stock_news_eastmoney(ticker: str, stock_name: str, limit: int = 5) -> List[dict]:
    """Fetch recent news for a held A-share stock via EastMoney search API."""
    keyword = stock_name if stock_name and stock_name != ticker else ticker.split(".")[0]
    param = json.dumps({
        "uid": "",
        "keyword": keyword,
        "type": ["cmsArticleWebOld"],
        "client": "web",
        "clientType": "web",
        "clientVersion": "curr",
        "param": {
            "cmsArticleWebOld": {
                "searchScope": "default",
                "sort": "default",
                "pageIndex": 1,
                "pageSize": limit,
                "preTag": "",
                "postTag": "",
            }
        },
    }, ensure_ascii=False)
    url = (
        "https://search-api-web.eastmoney.com/search/jsonp?cb=j&param="
        + urllib.parse.quote(param)
    )
    raw = _get_text(url, timeout=10)
    if not raw or "(" not in raw:
        return []
    try:
        inner = raw[raw.find("(") + 1 : raw.rfind(")")]
        obj = json.loads(inner)
        rows = ((obj.get("result") or {}).get("cmsArticleWebOld") or [])
    except Exception:
        return []
    out: List[dict] = []
    for r in rows[:limit]:
        title = _strip_html(r.get("title") or "")
        if not title:
            continue
        pub = str(r.get("date") or "").strip()
        ts_iso = pub.replace(" ", "T") + "+08:00" if len(pub) >= 16 else datetime.now(BJ_TZ).isoformat()
        out.append({
            "headline": title,
            "summary": _strip_html(r.get("content") or "")[:200],
            "source": str(r.get("mediaName") or "东方财富"),
            "url": str(r.get("url") or ""),
            "published_at": ts_iso,
        })
    return out


def score_news_item(item: dict) -> dict:
    """Deterministically classify policy level, sentiment, and affected A-share themes."""
    text = f"{item.get('headline', '')} {item.get('summary', '')}"
    src = str(item.get("source") or "")

    # 1. Authority / Policy Level
    policy_level = "NEWS"
    authorities: List[str] = []
    if "政府网" in src or "国务院" in src:
        policy_level = "S"
        authorities.append("国务院")
    for kw in S_LEVEL_AUTHORITIES:
        if kw in text:
            policy_level = "S"
            if kw not in authorities:
                authorities.append(kw)
    if policy_level != "S":
        for kw in A_LEVEL_AUTHORITIES:
            if kw in text:
                policy_level = "A"
                if kw not in authorities:
                    authorities.append(kw)

    # 2. Sentiment & Policy Stance delta
    delta = 0.0
    matched_pos: List[str] = []
    matched_neg: List[str] = []
    for kw, w in BULLISH_POLICY_KW:
        if kw in text:
            delta += w
            matched_pos.append(kw)
    for kw, w in BEARISH_POLICY_KW:
        if kw in text:
            delta += w
            matched_neg.append(kw)

    if policy_level == "NEWS" and (matched_pos or matched_neg) and any(
        w in text for w in ("政策", "印发", "意见", "通知", "实施方案", "行动计划", "补贴", "会议")
    ):
        policy_level = "B"

    # 3. Theme mapping
    themes: List[str] = []
    for theme, kws in THEME_KEYWORDS.items():
        if any(kw in text for kw in kws):
            themes.append(theme)

    if delta >= 3.5:
        sentiment = "bullish"
    elif delta <= -3.5:
        sentiment = "bearish"
    else:
        sentiment = "neutral"

    # Build deterministic one-line rationale
    if matched_pos and not matched_neg:
        rationale = f"政策/催化关键词：{', '.join(matched_pos[:3])}"
    elif matched_neg and not matched_pos:
        rationale = f"风险/压制关键词：{', '.join(matched_neg[:3])}"
    elif matched_pos and matched_neg:
        rationale = f"多空交织：利好({', '.join(matched_pos[:2])}) vs 承压({', '.join(matched_neg[:2])})"
    elif themes:
        rationale = f"关联主线：{', '.join(themes[:3])}"
    else:
        rationale = "常规市场跟踪"

    enriched = dict(item)
    enriched.update({
        "policy_level": policy_level,      # S | A | B | NEWS
        "authorities": authorities[:4],
        "sentiment": sentiment,            # bullish | bearish | neutral
        "policy_delta": round(delta, 2),
        "themes": themes[:4],
        "rationale": rationale,
        "is_policy": policy_level in ("S", "A", "B"),
    })
    return enriched


def aggregate_policy_signal(items: List[dict], asof_date: str) -> dict:
    """Aggregate scored policy/news items into a bounded causal Policy Pulse (0..100) + 10-theme tilts."""
    raw_macro_delta = 0.0
    theme_raw: Dict[str, float] = {t: 0.0 for t in THEME_KEYWORDS}
    s_count = 0
    a_count = 0
    bull_pol = 0
    bear_pol = 0

    for it in items:
        lvl = it.get("policy_level")
        mult = 1.5 if lvl == "S" else (1.15 if lvl == "A" else (0.85 if lvl == "B" else 0.45))
        d = float(it.get("policy_delta") or 0.0)
        if lvl == "S":
            s_count += 1
        elif lvl == "A":
            a_count += 1
        if it.get("is_policy"):
            if d > 2.0:
                bull_pol += 1
            elif d < -2.0:
                bear_pol += 1
        raw_macro_delta += d * mult
        for th in it.get("themes") or []:
            if th in theme_raw:
                # Theme tilt uses item sentiment (+2.5 base for positive policy mention)
                step = d if abs(d) >= 2.0 else (2.0 if it.get("is_policy") else 0.5)
                theme_raw[th] += step * mult

    # Map raw_macro_delta smoothly into [10, 95] centered at 50
    pulse_score = max(10.0, min(95.0, 50.0 + raw_macro_delta * 0.75))
    if pulse_score >= 68:
        stance = "POLICY_STIMULUS"
        stance_zh = "强政策催化 / 宽松护盘"
    elif pulse_score >= 56:
        stance = "POLICY_FRIENDLY"
        stance_zh = "政策偏暖 / 结构支持"
    elif pulse_score <= 34:
        stance = "POLICY_TIGHTENING"
        stance_zh = "政策收紧 / 外部冲击警戒"
    elif pulse_score <= 44:
        stance = "POLICY_CAUTIOUS"
        stance_zh = "监管偏慎 / 控温震荡"
    else:
        stance = "POLICY_NEUTRAL"
        stance_zh = "政策中性 / 存量博弈"

    # Normalize theme tilts to [-1.0, +1.0]
    theme_tilts: Dict[str, float] = {}
    for th, val in theme_raw.items():
        norm = max(-1.0, min(1.0, val / 18.0))
        theme_tilts[th] = round(norm, 3)

    ranked_themes = sorted(theme_tilts.items(), key=lambda kv: kv[1], reverse=True)
    top_bull_themes = [{"theme": k, "score": v, "etf": au.POLICY_THEME_TO_ETF.get(k, "")} for k, v in ranked_themes if v >= 0.15][:4]
    top_bear_themes = [{"theme": k, "score": v, "etf": au.POLICY_THEME_TO_ETF.get(k, "")} for k, v in reversed(ranked_themes) if v <= -0.15][:3]

    return {
        "schema_version": "cn_policy_signal.v1",
        "asof_date": asof_date,
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "policy_pulse_score": round(pulse_score, 1),
        "stance": stance,
        "stance_zh": stance_zh,
        "counts": {
            "total_items": len(items),
            "s_level": s_count,
            "a_level": a_count,
            "bullish_policy": bull_pol,
            "bearish_policy": bear_pol,
        },
        "theme_tilts": theme_tilts,
        "top_bull_themes": top_bull_themes,
        "top_bear_themes": top_bear_themes,
        "ai_summary": None,
        "ai_model": None,
    }


def maybe_ai_enhance(policy_items: List[dict], signal: dict) -> Optional[dict]:
    """Optional AI policy brief using existing CLAWSOCKET credentials (locked to deepseek-flash)."""
    api_key = (os.environ.get("CLAWSOCKET_API_KEY") or "").strip()
    base_url = (os.environ.get("CLAWSOCKET_BASE_URL") or "").strip().rstrip("/")
    if not api_key or not base_url or not policy_items:
        return None
    model = os.environ.get("CLAWSOCKET_LIVE_MODEL") or os.environ.get("GPT_MODEL") or "deepseek-flash"

    top_lines = []
    for idx, it in enumerate(policy_items[:12], 1):
        top_lines.append(
            f"{idx}. [{it['policy_level']}级|{it['source']}] {it['headline']} "
            f"(初步标签:{it['sentiment']}, 行业:{','.join(it.get('themes') or ['宏观'])})"
        )
    prompt = (
        "你是A股首席宏观政策与量化策略研究员。请根据以下最新中国政策与权威财经快讯，"
        "严格用 JSON 输出（不要 markdown 代码块）：\n"
        '{"executive_summary": "80-140字中文总览：当前政策基调、资金与风险偏好影响、最核心1-2条政策主线",'
        ' "policy_regime": "宽松刺激|结构支持|中性震荡|监管偏慎|外部承压",'
        ' "key_beneficiaries": ["行业1", "行业2", "行业3"],'
        ' "key_risks": ["风险点1", "风险点2"]}\n\n'
        "最新政策与快讯：\n" + "\n".join(top_lines)
    )
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "只输出合法 JSON，不编造未出现的数据，不给个股买卖建议。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_tokens": 500,
    }).encode("utf-8")

    endpoint = f"{base_url}/chat/completions" if base_url.endswith("/v1") else f"{base_url}/v1/chat/completions"
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "cn-policy-terminal/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
        content = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
        m = re.search(r"\{[\s\S]*\}", content)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        if isinstance(parsed, dict) and parsed.get("executive_summary"):
            parsed["model"] = body.get("model") or model
            return parsed
    except Exception as e:
        print(f"[INFO] Optional AI policy summary skipped ({type(e).__name__}: {e})")
    return None


def collect_held_tickers() -> List[Tuple[str, str]]:
    """Read currently open stock positions from a_ledger_positions.csv."""
    out: List[Tuple[str, str]] = []
    if POSITIONS_FILE.exists():
        try:
            with POSITIONS_FILE.open("r", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    if str(row.get("status") or "OPEN").upper() != "OPEN":
                        continue
                    tk = str(row.get("ticker") or "").strip().upper()
                    nm = str(row.get("name") or au.get_asset_name(tk))
                    if tk and not au.is_etf(tk):
                        out.append((tk, nm))
        except Exception:
            pass
    return out[:12]


def dedupe_items(items: List[dict]) -> List[dict]:
    seen = set()
    out: List[dict] = []
    for it in items:
        key = hashlib.md5(re.sub(r"\W+", "", str(it.get("headline") or ""))[:36].encode("utf-8")).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Fetch A-share policy & financial news")
    ap.add_argument("--no-ai", action="store_true", help="Disable optional AI summary")
    args = ap.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    asof_date = datetime.now(BJ_TZ).strftime("%Y-%m-%d")

    raw_items: List[dict] = []
    sources_ok: List[str] = []
    for name, fn in [
        ("中国政府网", fetch_gov_cn_policies),
        ("财联社电报", fetch_cls_telegraph),
        ("部委政策要闻", fetch_eastmoney_policy_articles),
        ("东方财富宏观", lambda: fetch_eastmoney_fastnews(limit=35, column="101", label="东方财富宏观")),
        ("东方财富焦点", lambda: fetch_eastmoney_fastnews(limit=35, column="102", label="东方财富快讯")),
    ]:
        try:
            got = fn()
            if got:
                raw_items.extend(got)
                sources_ok.append(f"{name}({len(got)})")
        except Exception as e:
            print(f"[WARN] Source {name} failed: {e}")

    scored = [score_news_item(x) for x in dedupe_items(raw_items)]
    scored.sort(key=lambda x: str(x.get("published_at") or ""), reverse=True)

    policy_items = [x for x in scored if x.get("is_policy")][:35]
    market_news = [x for x in scored if not x.get("is_policy")][:40]

    # Held stock linked news
    ticker_news: Dict[str, List[dict]] = {}
    for tk, nm in collect_held_tickers():
        try:
            sn = [score_news_item(x) for x in fetch_stock_news_eastmoney(tk, nm, limit=4)]
            if sn:
                ticker_news[f"{tk} {nm}"] = sn
            time.sleep(0.15)
        except Exception:
            continue

    signal = aggregate_policy_signal(scored, asof_date=asof_date)

    ai_brief = None if args.no_ai else maybe_ai_enhance(policy_items or scored[:10], signal)
    if ai_brief:
        signal["ai_summary"] = ai_brief.get("executive_summary")
        signal["ai_regime"] = ai_brief.get("policy_regime")
        signal["ai_beneficiaries"] = ai_brief.get("key_beneficiaries") or []
        signal["ai_risks"] = ai_brief.get("key_risks") or []
        signal["ai_model"] = ai_brief.get("model")

    news_payload = {
        "schema_version": "cn_policy_news.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "asof_date": asof_date,
        "sources": sources_ok,
        "policy_signal": {
            "policy_pulse_score": signal["policy_pulse_score"],
            "stance": signal["stance"],
            "stance_zh": signal["stance_zh"],
            "top_bull_themes": signal["top_bull_themes"],
            "top_bear_themes": signal["top_bear_themes"],
            "ai_summary": signal["ai_summary"],
            "ai_model": signal["ai_model"],
        },
        "policy_items": policy_items,
        "market_news": market_news,
        "ticker_news": ticker_news,
        "error": None if scored else "all_sources_empty",
    }

    # Fail-closed R1: don't overwrite good existing snapshot with empty fetch
    if not scored and NEWS_OUT.exists():
        print("[WARN] All news sources empty; keeping previous policy_news.json")
        return 0

    NEWS_OUT.write_text(json.dumps(news_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    SIGNAL_OUT.write_text(json.dumps(signal, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        f"[OK] Policy & News updated: sources={sources_ok}, "
        f"policy={len(policy_items)}, market={len(market_news)}, "
        f"pulse={signal['policy_pulse_score']}/100 ({signal['stance_zh']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
