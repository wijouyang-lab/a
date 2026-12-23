# -*- coding: utf-8 -*-
"""Comprehensive verification tests for the A-Share Quant & Policy Terminal."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import a_paper_ledger as ledger
import a_strategy_engine as eng
import a_universe as au
import cn_market_calendar as cal
import deepseek_client as ds
import dashboard.fetch_sectors_cn as sec_mod
import shadow_race_cn as race
from dashboard import fetch_policy_news as pol
from scripts import build_attribution_cn as attr
from scripts import weekly_digest_cn as wd


def _build_synthetic_market(n_days: int = 260, seed: int = 42) -> pd.DataFrame:
    """Create a realistic synthetic A-share + 26 ETF OHLCV dataset."""
    rng = np.random.default_rng(seed)
    dates = cal.trading_days_between("2025-07-01", "2026-12-15")[-n_days:]
    n_days = len(dates)
    tickers = [e.ts_code for e in au.ETF_SPECS] + [c for c, _, _ in au.SEED_ASHARE_STOCKS[:30]]
    rows = []
    # Common market factor + idiosyncratic drift
    mkt = rng.normal(0.0005, 0.011, size=n_days)
    for tk in tickers:
        is_e = au.is_etf(tk)
        base = 100.0 if tk == au.SAFE_CASH_ETF else (4.0 if is_e else float(rng.uniform(12.0, 90.0)))
        if tk == au.SAFE_CASH_ETF:
            rets = np.full(n_days, 0.018 / 252.0)
        elif tk in ("511260.SH", "511090.SH", "511010.SH"):
            rets = rng.normal(0.00025, 0.003, size=n_days) - 0.12 * mkt
        elif tk == "518880.SH":
            rets = rng.normal(0.00045, 0.008, size=n_days)
        else:
            beta = 1.0 if is_e else float(rng.uniform(0.65, 1.35))
            alpha = float(rng.normal(0.0003, 0.0006))
            idio = rng.normal(alpha, 0.012 if is_e else 0.018, size=n_days)
            rets = np.clip(beta * mkt + idio, -0.095, 0.095)
        prices = base * np.cumprod(1.0 + rets)
        for i, d in enumerate(dates):
            c = round(float(prices[i]), 4)
            o = round(float(prices[i - 1] * (1.0 + rng.normal(0, 0.003))) if i > 0 else c, 4)
            h = round(max(o, c) * 1.01, 4)
            l = round(min(o, c) * 0.99, 4)
            amt = float(rng.uniform(2.0e8, 1.5e9))
            rows.append({
                "date": d, "ticker": tk, "open": o, "high": h, "low": l,
                "close": c, "adj_close": c, "volume": amt / max(c, 0.1),
                "amount": amt, "pct_chg": round(float(rets[i] * 100.0), 4),
            })
    return pd.DataFrame(rows)


def test_calendar_and_month_end():
    assert not cal.is_trading_day("2026-01-01")  # New Year holiday
    assert not cal.is_trading_day("2026-05-02")  # Saturday
    assert cal.is_trading_day("2026-05-06")
    assert cal.next_trading_day("2026-05-01") == "2026-05-06"
    # Last trading day of April 2026 is 2026-04-30
    assert cal.is_month_end_session("2026-04-30")
    assert not cal.is_month_end_session("2026-04-29")


def test_ashare_lots_and_fees():
    assert ledger.round_lots(1299.9) == 1200
    assert ledger.round_lots(99.9) == 0
    # Stock sell has 0.05% stamp duty + 0.025% commission; ETF sell has 0% stamp duty!
    stock_sell_fee = ledger.calc_fee("600519.SH", "SELL", 100000.0)
    etf_sell_fee = ledger.calc_fee("510300.SH", "SELL", 100000.0)
    stock_buy_fee = ledger.calc_fee("600519.SH", "BUY", 100000.0)
    assert abs(stock_sell_fee - 75.0) < 0.01
    assert abs(etf_sell_fee - 25.0) < 0.01
    assert abs(stock_buy_fee - 25.0) < 0.01
    # Min commission ¥5
    assert ledger.calc_fee("510300.SH", "BUY", 5000.0) == 5.0


def test_policy_scoring_and_aggregation():
    items = [
        {
            "headline": "国务院常务会议部署降准降息与超长期特别国债，大力支持半导体芯片自主可控与人工智能算力建设",
            "summary": "央行与财政部协同发力，推动中长期资金入市、促进以旧换新消费。",
            "source": "中国政府网·国务院",
            "url": "https://www.gov.cn/test",
            "published_at": "2026-12-16T09:00:00+08:00",
        },
        {
            "headline": "证监会严厉打击违规减持行为，加强资本市场并购重组支持力度",
            "summary": "提升投资者回报，鼓励央企市值管理与高股息分红。",
            "source": "财联社电报",
            "url": "https://www.cls.cn/test",
            "published_at": "2026-12-16T10:00:00+08:00",
        },
    ]
    scored = [pol.score_news_item(x) for x in items]
    assert scored[0]["policy_level"] == "S"
    assert scored[0]["sentiment"] == "bullish"
    assert "半导体科技" in scored[0]["themes"]
    assert "AI算力通信" in scored[0]["themes"]

    sig = pol.aggregate_policy_signal(scored, "2026-12-16")
    assert sig["policy_pulse_score"] >= 65.0
    assert sig["stance"] in ("POLICY_STIMULUS", "POLICY_FRIENDLY")
    assert sig["theme_tilts"]["半导体科技"] > 0.0


def test_all_12_strategies_respect_hard_caps():
    df = _build_synthetic_market(n_days=230)
    tmp_p = ROOT / ".pytest_tmp" / "synth_prices.csv"
    tmp_p.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(tmp_p, index=False)

    _, theme_map = ledger.load_universe_meta()
    adj_stk, _, _, amt_stk, etf_adj, _ = ledger.load_price_matrices(tmp_p)
    pol_sig = {"policy_pulse_score": 72.0, "theme_tilts": {"半导体科技": 0.8, "AI算力通信": 0.6}}

    for spec in eng.STRATEGY_CATALOG:
        sid = spec["id"]
        w, diag = eng.compute_a_targets(adj_stk, amt_stk, etf_adj, theme_map, mode=sid, policy_signal=pol_sig)
        tot = sum(w.values())
        assert tot <= eng.MAX_TOTAL + 1e-3, f"{sid} exceeded MAX_TOTAL: {tot}"
        for tk, wt in w.items():
            if not au.is_etf(tk):
                assert wt <= eng.MAX_SINGLE_STOCK + 1e-3, f"{sid} {tk} exceeded 10%: {wt}"
        assert diag["max_sector_pct"] <= 25.1, f"{sid} sector cap violated: {diag['max_sector_pct']}"
        assert 0.0 <= diag["thermometer"]["score_100"] <= 100.0


def test_end_to_end_causal_t1_ledger_and_race(tmp_path):
    df = _build_synthetic_market(n_days=240)
    # Day N-1 scan -> Day N execute + mark + shadow race + attribution
    dates = sorted(df["date"].unique())
    d_scan = dates[-2]
    d_exec = dates[-1]

    # Write price file up to d_scan
    df[df["date"] <= d_scan].to_csv(tmp_path / "quant_price_history_cn.csv", index=False)
    (tmp_path / "dashboard" / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dashboard" / "data" / "policy_signal.json").write_text(
        json.dumps({"policy_pulse_score": 68.0, "stance_zh": "政策偏暖", "theme_tilts": {"半导体科技": 0.7}}),
        encoding="utf-8",
    )

    # 1. Scan at d_scan close -> creates T+1 pending BUY orders
    ledger.run_scan(tmp_path)
    pend = pd.read_csv(tmp_path / "a_ledger_pending_orders.csv")
    assert len(pend) > 0
    assert (pend["status"] == "PENDING_NEXT_OPEN").all()
    assert all(int(s) % 100 == 0 and int(s) >= 100 for s in pend["shares"])

    # 2. Advance price history to d_exec -> execute fills orders at d_exec open!
    df.to_csv(tmp_path / "quant_price_history_cn.csv", index=False)
    ledger.run_execute(tmp_path)
    meta = ledger.run_mark(tmp_path)
    dash = ledger.export_dashboard(tmp_path)

    assert meta["equity"] > 0
    assert dash["portfolio"]["positions_count"] > 0
    assert all(p["shares"] % 100 == 0 for p in dash["portfolio"]["positions"])

    # 3. Shadow race + attribution + weekly digest
    r_out = race.run_shadow_race(tmp_path)
    assert len(r_out["strategies"]) == 29
    assert (tmp_path / "strategy_registry.json").exists()

    at_out = attr.build_attribution(tmp_path)
    assert "underwater_curves" in at_out
    assert len(at_out["positions_risk"]) > 0

    wd_out = wd.build_weekly_digest(tmp_path)
    assert "A20_STK_ALLWEATHER_55" in wd_out["headline_zh"]


def test_deepseek_client_lock():
    assert ds.resolve_deepseek_config({}) is None
    # Official DeepSeek key -> deepseek-flash (DeepSeek-V4.1-Flash-1214)
    ep, key, mod = ds.resolve_deepseek_config({"DEEPSEEK_API_KEY": "sk-test"})
    assert ep == "https://api.deepseek.com/v1/chat/completions"
    assert key == "sk-test" and mod == "deepseek-flash"
    # Non-DeepSeek model name coerced back to deepseek-flash
    ep2, key2, mod2 = ds.resolve_deepseek_config({
        "DEEPSEEK_API_KEY": "sk-test2",
        "DEEPSEEK_BASE_URL": "https://api.deepseek.com/v1",
        "DEEPSEEK_MODEL": "claude-opus-4-8",
    })
    assert ep2 == "https://api.deepseek.com/v1/chat/completions"
    assert key2 == "sk-test2" and mod2 == "deepseek-flash"


def test_qdii_premium_guardrail():
    # Case A: 513100 at +12% while sister 513110 is at +3.0% -> swaps to 513110.SH
    prems_swap = [
        {"ticker": "513100.SH", "premium_pct": 12.0},
        {"ticker": "513110.SH", "premium_pct": 3.0},
    ]
    w_out, notes = ledger.apply_qdii_premium_guardrail({"513100.SH": 0.12, "511090.SH": 0.25}, prems_swap, {})
    assert "513100.SH" not in w_out and abs(w_out["513110.SH"] - 0.12) < 1e-4
    assert len(notes) == 1

    # Case B: All Nasdaq sister ETFs >= +8% bubble -> blocks new buy & parks in 511090 + 518880
    prems_bubble = [
        {"ticker": "513100.SH", "premium_pct": 22.5},
        {"ticker": "513110.SH", "premium_pct": 17.9},
    ]
    w_out2, notes2 = ledger.apply_qdii_premium_guardrail({"513100.SH": 0.10, "511090.SH": 0.20}, prems_bubble, {})
    assert "513100.SH" not in w_out2 and "513110.SH" not in w_out2
    assert abs(w_out2["511090.SH"] - 0.25) < 1e-4 and abs(w_out2["518880.SH"] - 0.05) < 1e-4
    assert len(notes2) == 1


def test_lot_affordability_filter():
    # On ¥500k account, ¥1,450/share stock requires ¥145,000 for 100 shares (> ¥39k target budget)
    # -> dropped and weight redistributed to affordable stocks up to 10% cap each.
    px = pd.DataFrame({
        "600519.SH": [1450.0],
        "601398.SH": [6.5],
        "000651.SZ": [42.0],
        "511090.SH": [124.0],
    }, index=["2026-12-16"])
    tgt = {"600519.SH": 0.08, "601398.SH": 0.06, "000651.SZ": 0.06, "511090.SH": 0.25}
    meta = {"600519.SH": {"name": "贵州茅台"}, "601398.SH": {"name": "工商银行"}, "000651.SZ": {"name": "格力电器"}}
    w_out, notes = ledger.apply_lot_affordability_filter(tgt, px, 500000.0, {}, meta, max_single_stock=0.10)
    assert "600519.SH" not in w_out
    assert abs(w_out["601398.SH"] - 0.10) < 1e-4 and abs(w_out["000651.SZ"] - 0.10) < 1e-4
    assert len(notes) == 1 and "贵州茅台" in notes[0]


def test_all_31_sectors_scoring():
    assert len(sec_mod.SW31_SPECS) == 31
    assert len({c for c, _, _ in sec_mod.SW31_SPECS}) == 31
    sample = [
        {"code": "BK1215", "name": "通信", "group": "科技TMT", "chg_1d": 2.1, "chg_5d": 4.0, "chg_10d": 5.0, "chg_60d": 12.0, "chg_ytd": 18.0, "main_flow_yi": 30.5},
        {"code": "BK1283", "name": "银行", "group": "金融地产", "chg_1d": 0.1, "chg_5d": 0.5, "chg_10d": 1.0, "chg_60d": 2.0, "chg_ytd": 6.0, "main_flow_yi": 2.1},
        {"code": "BK0437", "name": "煤炭", "group": "周期资源", "chg_1d": -1.5, "chg_5d": -3.0, "chg_10d": -4.0, "chg_60d": -8.0, "chg_ytd": -10.0, "main_flow_yi": -12.4},
    ]
    sec_mod._rank_scores(sample)
    assert sample[0]["strength_score"] == 100.0 and sample[0]["strength_tier"] == "强势主线"
    assert sample[2]["strength_score"] == 0.0 and sample[2]["strength_tier"] == "弱势承压"
    packed = sec_mod._pack_payload(sample, {"code": "000300", "name": "沪深300"}, source="unit-test")
    assert packed["total"] == 3 and packed["up_sectors"] == 2 and packed["down_sectors"] == 1
    assert packed["top_1d"][0]["name"] == "通信" and packed["bottom_1d"][0]["name"] == "煤炭"


def test_ast_guard_and_dryrun_t1():
    from scripts.ast_lookahead_guard_cn import run_ast_guard
    from scripts.qmt_ptrade_dryrun_cn import simulate_order_blueprint
    ok, findings, cnt = run_ast_guard()
    assert ok and cnt >= 6, f"AST violations: {findings}"
    # Same-day sell of A-share stock must be T+1 blocked!
    b_lock = simulate_order_blueprint("601398.SH", "工商银行", "SELL", 1000, 8.65, "2026-12-23", "2026-12-23")
    assert b_lock["t1_locked"] and b_lock["status"] == "BLOCKED"
    # Next-day sell must be READY_DRY_RUN with 100-share integer lots
    b_ok = simulate_order_blueprint("601398.SH", "工商银行", "SELL", 1000, 8.65, "2026-12-22", "2026-12-23")
    assert (not b_ok["t1_locked"]) and b_ok["status"] == "READY_DRY_RUN" and b_ok["limit_band_pct"] == 10


def test_cn_mcp_readonly_server():
    from ai_pm_cn.mcp_server_cn import handle_jsonrpc_request
    init = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init["result"]["serverInfo"]["name"] == "cn-ashare-quant-mcp"
    lst = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = lst["result"]["tools"]
    assert len(tools) == 12
    # Physically isolated: zero live broker order tools
    assert not any("place_order" in t["name"] or "execute_trade" in t["name"] for t in tools)
    # Notifications return None cleanly
    assert handle_jsonrpc_request({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    # Sample live calls
    r1 = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_cn_portfolio_snapshot", "arguments": {}}})
    assert r1["result"]["structuredContent"]["positions_count"] > 0
    r2 = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "simulate_cn_whatif_crash", "arguments": {"csi300_crash_pct": -20}}})
    assert r2["result"]["structuredContent"]["est_saved_by_shield_and_stops_cny"] > 0


if __name__ == "__main__":
    import tempfile
    test_calendar_and_month_end()
    test_ashare_lots_and_fees()
    test_policy_scoring_and_aggregation()
    test_deepseek_client_lock()
    test_qdii_premium_guardrail()
    test_lot_affordability_filter()
    test_all_31_sectors_scoring()
    test_ast_guard_and_dryrun_t1()
    test_cn_mcp_readonly_server()
    test_all_12_strategies_respect_hard_caps()
    with tempfile.TemporaryDirectory() as td:
        test_end_to_end_causal_t1_ledger_and_race(Path(td))
    print("ALL TESTS PASSED!")
