#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase 42 移植：A 股 60 分钟盘中执行微结构审计（09:30 / 10:30 / 13:00 / 14:00 下单时点对比）。

数据：yfinance 真实 60 分钟 K 线（.SS / .SZ，最长约 730 天），覆盖核心宽基/红利/黄金/国债 ETF 与蓝筹龙头。
问题：信号在 T 日收盘确定、T+1 执行，那么 T+1 在哪个小时下单最省成本？
指标（每个时段、每只标的、每日）：
  - bar_range_bps：该小时 (High-Low)/Open，衡量执行噪声；
  - dev_vs_twap_bps：该小时开盘价相对"全日 4 根小时线典型价均值（日内 TWAP 近似）"的绝对偏离，衡量相对基准的冲击/择时成本。
结论按 09:30 开盘下单 vs 其他时段，计算节省的 bps。
输出：dashboard/data/intraday_microstructure_cn.json + docs/PHASE42_CN_INTRADAY_MICROSTRUCTURE_REPORT.md
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dashboard" / "data" / "intraday_microstructure_cn.json"
REPORT = ROOT / "docs" / "PHASE42_CN_INTRADAY_MICROSTRUCTURE_REPORT.md"
BJ_TZ = timezone(timedelta(hours=8))

UNIVERSE: Dict[str, str] = {
    "510300.SS": "沪深300ETF", "510500.SS": "中证500ETF", "159915.SZ": "创业板ETF",
    "512890.SS": "红利低波ETF", "518880.SS": "黄金ETF", "511260.SS": "十年国债ETF",
    "600519.SS": "贵州茅台", "601398.SS": "工商银行", "000651.SZ": "格力电器",
    "300750.SZ": "宁德时代", "600036.SS": "招商银行",
}
# Yahoo 对 A 股 60m 线的时间标签：09:30(09:30-10:30)、10:30(10:30-11:30)、11:30(午间收盘零振幅桩，剔除)、
# 12:30(实为 13:00-13:30 午盘开盘)、13:30(13:30-14:30)、14:30(14:30-15:00 尾盘)。
SLOTS = ["09:30", "10:30", "12:30", "13:30", "14:30"]
SLOT_LABEL_ZH = {"09:30": "09:30 开盘", "10:30": "10:30 上午后段", "12:30": "13:00 午盘开盘", "13:30": "13:30 午盘中段", "14:30": "14:30 尾盘"}


def fetch_60m(tk: str) -> pd.DataFrame:
    import yfinance as yf
    df = yf.download(tk, period="730d", interval="60m", progress=False, auto_adjust=False)
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    idx = df.index
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    df.index = idx.tz_convert("Asia/Shanghai")
    return df[["Open", "High", "Low", "Close"]].dropna()


def audit_ticker(df: pd.DataFrame) -> Dict[str, Dict[str, float]]:
    df = df.copy()
    df["slot"] = df.index.strftime("%H:%M")
    df["day"] = df.index.strftime("%Y-%m-%d")
    df = df[df["slot"].isin(SLOTS)]
    df = df[(df["Open"] > 0) & (df["High"] >= df["Low"])]
    df["typ"] = (df["High"] + df["Low"] + df["Close"]) / 3.0
    full = df.groupby("day")["slot"].transform("count") == len(SLOTS)
    df = df[full]
    twap = df.groupby("day")["typ"].transform("mean")
    df["range_bps"] = (df["High"] - df["Low"]) / df["Open"] * 1e4
    df["dev_bps"] = (df["Open"] / twap - 1.0).abs() * 1e4
    out = {}
    for s in SLOTS:
        sub = df[df["slot"] == s]
        if len(sub) < 30:
            continue
        out[s] = {
            "days": int(len(sub)),
            "median_range_bps": round(float(sub["range_bps"].median()), 2),
            "mean_dev_vs_twap_bps": round(float(sub["dev_bps"].mean()), 2),
        }
    return out


def main() -> Dict:
    per: Dict[str, Dict] = {}
    errors: List[str] = []
    for tk, nm in UNIVERSE.items():
        try:
            df = fetch_60m(tk)
            if df.empty:
                errors.append(f"{tk}: 无数据")
                continue
            res = audit_ticker(df)
            if res:
                per[tk] = {"name": nm, "first": str(df.index[0].date()), "last": str(df.index[-1].date()), "slots": res}
        except Exception as e:  # 网络/数据源失败如实记录
            errors.append(f"{tk}: {type(e).__name__}: {str(e)[:80]}")

    agg = {}
    for s in SLOTS:
        rng = [v["slots"][s]["median_range_bps"] for v in per.values() if s in v["slots"]]
        dev = [v["slots"][s]["mean_dev_vs_twap_bps"] for v in per.values() if s in v["slots"]]
        if rng:
            agg[s] = {"label_zh": SLOT_LABEL_ZH[s], "n_tickers": len(rng), "median_range_bps": round(float(np.median(rng)), 2),
                      "mean_dev_vs_twap_bps": round(float(np.mean(dev)), 2)}
    best = min(agg, key=lambda k: agg[k]["mean_dev_vs_twap_bps"]) if agg else None
    saved = None
    if best and "09:30" in agg:
        saved = round(agg["09:30"]["mean_dev_vs_twap_bps"] - agg[best]["mean_dev_vs_twap_bps"], 2)
    payload = {
        "schema": "intraday_microstructure_cn.v1",
        "generated_at": datetime.now(BJ_TZ).replace(microsecond=0).isoformat(),
        "source": "yfinance 60m bars (Asia/Shanghai)",
        "slots": SLOTS,
        "aggregate": agg,
        "best_slot": best,
        "bps_saved_vs_0930_open": saved,
        "per_ticker": per,
        "errors": errors,
        "recommendation_zh": (
            f"T 日收盘定信号，T+1 避开 09:30 开盘后第一小时，改在「{SLOT_LABEL_ZH.get(best, best)}」时段分批限价执行，"
            f"相对日内 TWAP 平均少偏离约 {saved} bps/笔（不改变信号，只改执行时点）。"
            if best and saved is not None else "数据不足，维持开盘后分批执行。"
        ),
        "research_only": True,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# Phase 42（A 股移植）：60 分钟盘中执行微结构审计",
        "", f"生成：{payload['generated_at']} · 数据：{payload['source']} · 覆盖 {len(per)} 只标的",
        "", "| 时段 (CST) | 标的数 | 小时振幅中位数 (bps) | 开盘价偏离日内 TWAP 均值 (bps) |", "|---|---:|---:|---:|",
    ]
    lines += [f"| {v['label_zh']} | {v['n_tickers']} | {v['median_range_bps']} | {v['mean_dev_vs_twap_bps']} |" for s, v in agg.items()]
    lines += ["", f"**结论**：{payload['recommendation_zh']}", "",
              "说明：偏离 TWAP 是择时/冲击成本的上界近似，不含买卖价差与佣金；Yahoo 的 A 股 60m 线每日 5 根有效线（11:30 零振幅午间桩已剔除；12:30 标签实为 13:00 午盘开盘、14:30 为半小时尾盘线，振幅天然偏小）。"]
    if errors:
        lines += ["", "## 数据获取失败", ""] + [f"- {e}" for e in errors]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"aggregate": agg, "best": best, "saved_bps": saved, "errors": errors}, ensure_ascii=False, indent=1))
    return payload


if __name__ == "__main__":
    main()
