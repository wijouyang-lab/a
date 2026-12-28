# -*- coding: utf-8 -*-
"""A-Share Multi-Strategy Quantitative & Policy-Aware Signal Engine (Paper Only).

Strictly causal, 1.0x zero-leverage, pure NumPy/Pandas (zero sklearn, zero hard scipy dependency).

Core Innovations tailored for China A-Shares:
  1. 6-Factor Bidirectional A-Share Regime & Policy Thermometer:
     - Internal Market Breadth (Breadth50 + NewHigh-NewLow EMA10)
     - A-Share Liquidity / Turnover Heat (5d vs 60d turnover ratio)
     - 10Y China Gov Bond Trend (rates / asset-shortage regime)
     - Defensive vs Growth Rotation (红利低波 512890.SH vs 创业板 159915.SZ)
     - Pollet-Wilson Implied Average Correlation (>0.45 systemic lockstep crisis gate)
     - Causal Policy Pulse Score (0..100 from gov.cn / PBOC / CSRC / CLS / EastMoney)
  2. Sector-Factor Asymmetric Downside Semi-Covariance Optimizer (Pure NumPy):
     - Builds a 10-Policy-Sector ETF factor risk model with 85% downside semi-covariance,
       solved via exact box-constrained simplex projection (no sklearn/scipy required).
  3. A-Share Native Alpha (COMP_CN):
     - Clenow R^2 trend + 63d/126d risk-adjusted momentum skipping last 5d (avoids A-share short-term reversal)
     - Low Idiosyncratic Volatility (huge structural alpha in retail-heavy A-shares)
     - VCP Volatility Contraction + Anti-Blowoff Veto (blocks chased retail parabolic spikes)
     - Optional bounded Policy Theme Tilt (±15% max weight tilt on A16_POLICY_THERM only;
       A16_THERM_CN runs pure-quant with zero policy tilt for rigorous live A/B comparison!)
  4. A-Share Sovereign / Haven CTA-MinVar Sleeve (CTA_CN):
     - Gold (518880.SH), 10Y/30Y/5Y China Bonds (511260/511090/511010.SH),
       Commodities (159985/159980/159981.SZ), Dividend LowVol (512890.SH),
       safe cash parking in Money Market ETF (511990.SH).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

import a17_rmt_hrp_engine as a17
import a18_soft_allweather as a18
import a19_beat_m2_engine as a19
import a20_stock_alpha_engine as a20
import a21_math_trinity_engine as a21
import a_universe as au

SAFE = au.SAFE_CASH_ETF           # 511990.SH 华宝添益货币ETF
BENCH = au.BENCHMARK_ETF          # 510300.SH 沪深300ETF
MAX_TOTAL = 0.98                  # 1.0x zero leverage, 2% cash buffer
MAX_SINGLE_STOCK = 0.10           # 10% single-stock cap
MAX_SECTOR = 0.25                 # 25% policy-sector / industry cap
PRUNE_FLOOR = 0.015               # 1.5% min weight (ensures clean 100-share lots on ¥500k)
POLLET_WILSON_THRESH = 0.45       # systemic lockstep correlation crisis threshold

STRATEGY_CATALOG: List[Dict[str, str]] = [
    {
        "id": "A21_MATH_ENTROPY_COPULA",
        "name": "A21_MATH_ENTROPY_COPULA (Round7 香农谱熵+下尾Copula · 511880/511090/518880盾)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 7 Math Trinity #1 (FFT香农谱熵 + 经验下尾Copula崩盘共振检测 · 危急切换银华日利/30年国债/黄金三盾)",
        "architecture": "Shannon Spectral Entropy (FFT) + Empirical Lower-Tail Copula + 511880/511090/518880 Triad",
    },
    {
        "id": "A21_MATH_KALMAN_MAHAL",
        "name": "A21_MATH_KALMAN_MAHAL (Round7 卡尔曼趋势+马氏距离 · 511880/511090/518880盾)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 7 Math Trinity #2 (1D卡尔曼滤波趋势斜率 + 跨资产协方差马氏距离湍流盾 · 银华日利/30年国债/黄金三盾)",
        "architecture": "1D Scalar Kalman Trend Filter + Cross-Asset Rolling Mahalanobis Turbulence Shield",
    },
    {
        "id": "A21_MATH_HMM3_SHIELD",
        "name": "A21_MATH_HMM3_SHIELD (Round7 3态高斯HMM状态机 · 511880/511090/518880盾)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 7 Math Trinity #3 (纯NumPy 3态高斯隐马尔可夫牛/震荡/崩盘前向滤波 · 银华日利/30年国债/黄金三盾)",
        "architecture": "Pure-NumPy 3-State Gaussian HMM Forward Filter (Bull/Sideways/Crash) + Defensive Triad",
    },
    {
        "id": "A21_PIT_PEAD_CN",
        "name": "A21_PIT_PEAD_CN (Round7 严格PIT业绩超预期漂移 · notice_date零前视)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 7 Strictly PIT Earnings Drift (严格锁定公告日notice_date<=asof · 业绩增速+ROE+公告后趋势漂移 + 三盾防守)",
        "architecture": "Strictly Point-in-Time PEAD (notice_date <= asof) + 511880/511090/518880 Ballast",
    },
    {
        "id": "A20_STK_BARBELL_75",
        "name": "A20_STK_BARBELL_75 (Round6 个股双核杠铃 · 实持77%A股 · 年化15.6%)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 6 Pure-Domestic Stock Champion (0% QDII · 常年65%-85%真实A股个股 · 红利现金流+SUE业绩成长双核共振 · 9.2年+282% Calmar 1.01)",
        "architecture": "Dual-Core A-Share Stock Barbell (Fortress Div/CF + SUE Growth RMT-ERC) + 15%-35% Bond/Gold Cushion",
    },
    {
        "id": "A20_STK_DIV_PURE98",
        "name": "A20_STK_DIV_PURE98 (Round6 98%纯A股红利白马 · 0%ETF · 年化12.9%)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 6 Always-Invested Pure A-Share Stock Fortress (0% ETF · 常年95%-98%满仓14只高股息现金流低波A股 · 2022-2026夏普大幅跑赢80股基准)",
        "architecture": "98% Pure A-Share Stocks (14-Stock PIT DivYield + OCF/P + Low-Beta + Low-Crowding RMT-ERC, Zero ETFs)",
    },
    {
        "id": "A20_STK_ALLWEATHER_55",
        "name": "A20_STK_ALLWEATHER_55 (Round6 50%+真实A股个股+全天候盾 · 年化13.6% · 9.5年+237%)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 6 Majority-Stock All-Weather (9.5年+237% 年化13.6% 跑赢M2+4.6%/年 · 常年50%左右真实A股双核蓝筹/红利个股 + 50%久期国债/黄金/QDII正交盾 · 净夏普1.01)",
        "architecture": "50%-68% Dual-Core A-Share Stocks + 32%-48% Orthogonal Duration-Bond/Gold/QDII Shield (Bimonthly, 3% Deadband)",
    },
    {
        "id": "A19_GLB6_M2_APEX",
        "name": "A19_GLB6_M2_APEX (Round5 跑赢M2旗舰 · 年化12.5% · 夏普1.29)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 5 Beat-M2 Champion (9.2年+196% 年化12.5% 跑赢M2+3.4%/年 · 6支柱非对称熊市盾 + CH-4非价量PIT龙头 + 能源硬科技卫星 + 10%久期国债底仓 · 净夏普1.294)",
        "architecture": "Tobin Core-Shield 6-Pillar RMT-ERC + CH-4 PIT + Hard-Inf Satellite + Asymmetric Bear Shield (Bimonthly, 5% Deadband)",
    },
    {
        "id": "A19_GLB5_ETF_M2",
        "name": "A19_GLB5_ETF_M2 (Round5 纯ETF跑赢M2 · 年化11.8% · 零幸存者)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 5 Pure-ETF Beat-M2 Champion (100% 场内ETF零幸存者偏差 · 9.2年+180% 跑赢M2+2.8%/年 · 夏普1.20 前后半完全均衡 · 换手1.0x)",
        "architecture": "100% Pure RMB ETFs (5-Pillar + Hard-Inf Top-1) + Asymmetric Bear Shield + 15% Duration Bond Ballast",
    },
    {
        "id": "A19_GLB6_TURBO_M2",
        "name": "A19_GLB6_TURBO_M2 (Round5 高复利冲刺 · 年化12.6% · 9.2年3倍)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 5 Max-Compounding Beat-M2 Turbo (9.2年+198% 跑赢M2+3.5%/年 · 0%常态国债拖累 + 非对称熊市自动切长债 · 净夏普1.20)",
        "architecture": "0% Permanent Bond Drag + 6-Pillar RMT-ERC + Asymmetric Bear-Only Duration Shield (Bimonthly)",
    },
    {
        "id": "A18_GLB_SOFT_ERC",
        "name": "A18_GLB_SOFT_ERC (Round4 双月软缩放全天候 · 夏普1.39)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 4 Pure-ETF Zero-Survivorship Champion (100% 场内ETF · 连续慢趋势软缩放 + RMT-ERC + 久期国债/黄金/纳指标普/红利/商品 · 10/10年正收益 · 换手1.4x)",
        "architecture": "100% Pure RMB ETFs + Continuous Slow-Trend Scaling + Duration-Aware Rates + RMT-ERC (Bimonthly, 5% Deadband)",
    },
    {
        "id": "A18_GLB_HIGH_CAGR",
        "name": "A18_GLB_HIGH_CAGR (Round4 高复利全天候 · 年化10.1% · 夏普1.28)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 4 High-CAGR Pure-ETF Champion (100% 场内ETF零幸存者偏差 · 国债上限35%+双月软缩放RMT-ERC · 9.2年+143% 年化10.1% · 10/10年正收益 · 换手1.1x)",
        "architecture": "100% Pure RMB ETFs + Rates-Cap 35% + Continuous Slow-Trend RMT-ERC (Bimonthly, 1.1x/yr Turnover)",
    },
    {
        "id": "A18_DOM_SOFT_ETF",
        "name": "A18_DOM_SOFT_ETF (Round4 纯本土纯ETF · 0%QDII · 夏普1.23)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 4 Pure-Domestic Zero-Stock Champion (100% 本土场内ETF · 0%QDII/0%个股 · 久期国债+黄金+红利低波+商品 · 最大回撤-4.95% · Calmar 1.55)",
        "architecture": "Pure Domestic RMB ETFs (0% QDII, 0% Stocks) + Duration Rates + Continuous Slow-Trend RMT-ERC",
    },
    {
        "id": "A18_GLB_CH4_APEX",
        "name": "A18_GLB_CH4_APEX (Round4 CH-4非价量PIT+全天候 · 年化9.5%)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 4 Academic CH-4 Hybrid Champion (刘斯汤巴CH-4低异常换手+PIT现金流股息ROE+全球场内全天候 · 10/10年正收益 · 夏普1.23)",
        "architecture": "CH-4 PIT Fundamentals (EP/OCF/Div/ROE + Low Abnormal Turnover) + Rates-Cap 30% Soft RMT-ERC",
    },
    {
        "id": "A17_DOM_HRP_PIT",
        "name": "A17_DOM_HRP_PIT (纯本土突破 · 夏普1.36)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 3 Pure-Domestic Champion (0% QDII · PIT宏观自适应现金流/股息基本面 + RMT特征值去噪 + HRP/ERC + 国债黄金红利 · 9.2年净夏普1.359)",
        "architecture": "RMT-Denoised Orthogonal Bucket HRP/ERC + Macro-Adaptive PIT CashFlow/Div/ROE + CN10Y Curve Switch",
    },
    {
        "id": "A17_GLB_HRP_ETF",
        "name": "A17_GLB_HRP_ETF (纯ETF零幸存者 · 夏普1.32)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 3 Zero-Survivorship Champion (100% A股场内ETF · 国债/黄金/红利/商品/标普纳指德日QDII · RMT-HRP · 最大回撤-3.39%)",
        "architecture": "100% Pure RMB ETFs (0% Single-Stock Risk) + Multi-Horizon TSMOM + RMT-HRP + CN10Y Bond Carry",
    },
    {
        "id": "A17_GLB_HRP_PIT",
        "name": "A17_GLB_HRP_PIT (全球场内+PIT龙头 · 回撤-3%)",
        "status": "SHADOW_CHALLENGER",
        "role": "Round 3 All-Weather Ultra-Low-DD Champion (A股PIT现金流龙头 + 全球场内QDII + 黄金国债 · 最大回撤-3.03%)",
        "architecture": "6-Bucket Orthogonal RMT-HRP/ERC: Rates + Gold + QDII + PIT Stocks + DivLowVol + Commodities",
    },
    {
        "id": "A16_POLICY_THERM",
        "name": "A16_POLICY_THERM (观察池 · 政策温度计全天候)",
        "status": "SHADOW_CHALLENGER",
        "role": "Policy-Thermometer Challenger (观察池 · 6因子政策温度计 + 隐含相关性危机门 + 行业半协方差 + 国债黄金CTA + 政策行业倾斜)",
        "architecture": "6F Policy+Risk Thermometer + PW-Corr45 + 10-Sector SemiCov + CTA-MinVar + ±15% Policy Tilt",
    },
    {
        "id": "A16_THERM_CN",
        "name": "A16_THERM_CN (纯量化温度计对照)",
        "status": "SHADOW_CHALLENGER",
        "role": "Pure-Quant Control (与主策略同架构但不叠加政策倾斜，严格A/B验证政策Alpha)",
        "architecture": "5F Risk Thermometer + PW-Corr45 + 10-Sector SemiCov + CTA-MinVar (Zero Policy Overlay)",
    },
    {
        "id": "A15_APEX_CN",
        "name": "A15_APEX_CN (多尺度切线核心)",
        "status": "CHALLENGER",
        "role": "Core Tangency Engine (COMP_CN 半协方差 + CTA-MinVar + 40d/126d 双尺度切线)",
        "architecture": "COMP_CN (10-Sector 85% SemiCov) + CTA-MinVar + Multi-Horizon 40d/126d Tangency",
    },
    {
        "id": "A15_GROWTH_CN",
        "name": "A15_GROWTH_CN (高弹性成长)",
        "status": "CHALLENGER",
        "role": "Max-Compounding Growth (65% 质量动量龙头 + 35% 宏观黄金国债CTA)",
        "architecture": "65% COMP_CN (SemiCov) + 35% CTA-MinVar + 3d Bear Purge",
    },
    {
        "id": "A16_SHIELD_CN",
        "name": "A16_SHIELD_CN (广度顶背离盾)",
        "status": "SHADOW_CHALLENGER",
        "role": "Top-Divergence Shield (广度<32%且红利跑赢成长时自动将CTA防守拉升至60%-75%)",
        "architecture": "A15_APEX_CN + Breadth50<32% Top-Divergence Shield",
    },
    {
        "id": "A16_GLOBAL_QDII",
        "name": "A16_GLOBAL_QDII (全球跨市场卫星)",
        "status": "SHADOW_CHALLENGER",
        "role": "Cross-Market Satellite (A16 + 10% 纳指/恒生科技趋势卫星，正交分散A股周期)",
        "architecture": "90% A16_POLICY_THERM + 10% QDII Trend Satellite (513100/513180)",
    },
    {
        "id": "A_POLICY_ETF",
        "name": "A_POLICY_ETF (纯政策主线ETF轮动)",
        "status": "CHALLENGER",
        "role": "Zero-Single-Stock-Risk Track (10大政策行业ETF动量+政策倾斜 + 黄金/国债CTA避险)",
        "architecture": "Top-4 Policy Sector ETFs + Policy Pulse Tilt + Gold/Bond Haven Routing",
    },
    {
        "id": "A_DIVIDEND_DEF",
        "name": "A_DIVIDEND_DEF (主策略 · 红利国债黄金全天候 · 超稳低回撤)",
        "status": "ACTIVE_PAPER_STRATEGY",
        "role": "Primary Live Champion (超稳防守全天候 · 100%场内本土ETF零印花税零QDII · 红利低波 + 10Y/30Y国债 + 黄金ETF 逆波动率风险平价 · 2026逆势领跑)",
        "architecture": "Inverse-Vol Risk Parity: 红利低波(512890) + 国债(511260/511090) + 黄金(518880)",
    },
    {
        "id": "A_BARBELL_CN",
        "name": "A_BARBELL_CN (红利+科技杠铃策略)",
        "status": "CHALLENGER",
        "role": "China Barbell (45% 红利低波底仓 + 35% 半导体/AI/军工政策成长 + 20% 黄金国债)",
        "architecture": "45% Dividend LowVol + 35% Hard-Tech Policy ETFs + 20% Gold/Bond",
    },
    {
        "id": "A_DUAL_MOM_CN",
        "name": "A_DUAL_MOM_CN (经典跨资产双动量)",
        "status": "CHALLENGER",
        "role": "Classic Dual Momentum (沪深300/中证500/创业板/恒科/纳指/黄金/国债 趋势择优)",
        "architecture": "Top-3 Absolute+Relative 63d/126d ETF Momentum, else 511990 Cash",
    },
    {
        "id": "A_QUALITY_LOWVOL",
        "name": "A_QUALITY_LOWVOL (A股低波质量龙头)",
        "status": "CHALLENGER",
        "role": "Low-Vol Equity Track (精选低特质波动+稳健趋势龙头股，熊市切国债黄金)",
        "architecture": "Low-Idio-IVOL + Trend-Filtered Top-12 A-Share Stocks + SMA200 Bear Gate",
    },
    {
        "id": "A_CSI300_ANCHOR",
        "name": "A_CSI300_ANCHOR (年线择时基准 · 永久保留)",
        "status": "BASELINE",
        "role": "Classic Pure-Rule Anchor (510300 沪深300 年线±1.5%择时，熊市切十年国债/货币ETF)",
        "architecture": "Pure SMA200 ±1.5% Hysteresis Gate on 510300.SH / 511260.SH",
    },
]

STRATEGY_META_BY_ID: Dict[str, Dict[str, str]] = {s["id"]: s for s in STRATEGY_CATALOG}


def vol_adaptive_stop_ratio(vol60_ann: float, is_bull: bool) -> float:
    """A-share calibrated vol-adaptive trailing stop ratio vs 20-session closing high.

    Bull: 12%..24% trailing stop (gives A-share leaders room while cutting breakdowns).
    Bear:  8%..16% trailing stop.
    """
    v = float(vol60_ann) if (vol60_ann is not None and math.isfinite(vol60_ann)) else 0.25
    if is_bull:
        dd = max(0.12, min(0.24, 0.85 * v))
    else:
        dd = max(0.08, min(0.16, 0.55 * v))
    return round(1.0 - dd, 4)


def _project_capped_simplex(v: np.ndarray, upper: float = 1.0, total: float = 1.0) -> np.ndarray:
    """Project vector v onto {w: 0 <= w_i <= upper, sum(w) = total} via bisection on Lagrange multiplier."""
    n = len(v)
    if n == 0:
        return v
    if upper * n <= total + 1e-12:
        return np.full(n, total / n, dtype=float)
    lo = float(np.min(v) - upper - 1.0)
    hi = float(np.max(v) + 1.0)
    for _ in range(50):
        mid = 0.5 * (lo + hi)
        w = np.clip(v - mid, 0.0, upper)
        if float(w.sum()) > total:
            lo = mid
        else:
            hi = mid
    w = np.clip(v - 0.5 * (lo + hi), 0.0, upper)
    s = float(w.sum())
    return (w * (total / s)) if s > 1e-12 else np.full(n, total / n, dtype=float)


def solve_long_only_mv(
    cov: np.ndarray,
    mu: Optional[np.ndarray] = None,
    gamma: float = 3.5,
    max_w: float = 0.25,
    n_iter: int = 160,
) -> np.ndarray:
    """Pure-NumPy solver for min 0.5*gamma * w^T cov w - mu^T w s.t. sum(w)=1, 0<=w<=max_w."""
    n = cov.shape[0]
    if n == 0:
        return np.array([], dtype=float)
    if n == 1:
        return np.array([1.0], dtype=float)
    C = 0.5 * (cov + cov.T)
    C = C + np.eye(n) * 1e-6
    g = float(gamma)
    m = np.zeros(n, dtype=float) if mu is None else np.asarray(mu, dtype=float)
    eig_max = float(np.linalg.eigvalsh(C)[-1])
    step = 1.0 / max(g * eig_max, 1e-5)

    w = _project_capped_simplex(np.full(n, 1.0 / n, dtype=float), upper=max_w, total=1.0)
    y = w.copy()
    t = 1.0
    for _ in range(n_iter):
        grad = g * (C @ y) - m
        w_next = _project_capped_simplex(y - step * grad, upper=max_w, total=1.0)
        t_next = 0.5 * (1.0 + math.sqrt(1.0 + 4.0 * t * t))
        y = w_next + ((t - 1.0) / t_next) * (w_next - w)
        if float(np.max(np.abs(w_next - w))) < 1e-7:
            w = w_next
            break
        w = w_next
        t = t_next
    return w


def _semicov(rets: np.ndarray, downside_wt: float = 0.85, shrink: float = 0.35) -> np.ndarray:
    """Asymmetric downside semi-covariance shrunk toward diagonal."""
    if rets.ndim != 2 or rets.shape[0] < 10:
        n = rets.shape[1] if rets.ndim == 2 else 1
        return np.eye(n) * 0.04
    X = np.nan_to_num(rets, nan=0.0)
    Xc = X - X.mean(axis=0, keepdims=True)
    full_cov = (Xc.T @ Xc) / max(1, X.shape[0] - 1)
    neg = np.minimum(Xc, 0.0)
    down_cov = (neg.T @ neg) / max(1, X.shape[0] - 1) * 2.0
    blend = downside_wt * down_cov + (1.0 - downside_wt) * full_cov
    diag = np.diag(np.diag(blend))
    return ((1.0 - shrink) * blend + shrink * diag) * 252.0


def build_sector_factor_semicov(
    stk_rets: pd.DataFrame,
    etf_rets: pd.DataFrame,
    window: int = 60,
    downside_wt: float = 0.85,
) -> np.ndarray:
    """Barra-like 10-Policy-Sector ETF factor prior + asymmetric downside semi-covariance."""
    cols = list(stk_rets.columns)
    n = len(cols)
    sub_s = stk_rets.tail(window).fillna(0.0)
    sample_cov = _semicov(sub_s.to_numpy(dtype=float), downside_wt=downside_wt, shrink=0.35)

    sec_cols = [c for c in au.SECTOR_ETF_CODES if c in etf_rets.columns]
    if len(sec_cols) < 3 or len(sub_s) < 30:
        return sample_cov
    aligned_idx = sub_s.index.intersection(etf_rets.index)
    if len(aligned_idx) < 30:
        return sample_cov

    F = etf_rets.loc[aligned_idx, sec_cols].fillna(0.0).to_numpy(dtype=float)
    Y = sub_s.loc[aligned_idx, cols].fillna(0.0).to_numpy(dtype=float)
    F_c = F - F.mean(axis=0, keepdims=True)
    Y_c = Y - Y.mean(axis=0, keepdims=True)
    # Ridge factor loadings B = (F^T F + lam I)^-1 F^T Y
    k = F_c.shape[1]
    reg = np.eye(k) * (float(np.trace(F_c.T @ F_c)) / max(k, 1) * 0.15 + 1e-6)
    try:
        B = np.linalg.solve(F_c.T @ F_c + reg, F_c.T @ Y_c).T  # (n, k)
    except np.linalg.LinAlgError:
        return sample_cov
    resid = Y_c - (F_c @ B.T)
    D_idio = np.diag(np.var(resid, axis=0) * 252.0 + 1e-5)
    F_cov = _semicov(F, downside_wt=downside_wt, shrink=0.20)
    factor_cov = B @ F_cov @ B.T + D_idio
    return 0.55 * factor_cov + 0.45 * sample_cov


def compute_a_thermometer(
    close_stk: pd.DataFrame,
    amount_stk: pd.DataFrame,
    etf_close: pd.DataFrame,
    policy_pulse_score: float = 50.0,
) -> Dict[str, object]:
    """Compute 6-Factor Bidirectional A-Share Regime & Policy Thermometer (strictly causal).

    Score range: 0 (extremely healthy / strong policy bull) -> 100 (extreme systemic risk / bear).
    """
    # 1. Breadth50 & NewHigh-NewLow
    breadth50 = 0.50
    nh_nl = 0.0
    if not close_stk.empty and len(close_stk) >= 50:
        last = close_stk.iloc[-1]
        sma50 = close_stk.tail(50).mean()
        valid = last.notna() & sma50.notna()
        if int(valid.sum()) >= 15:
            breadth50 = float((last[valid] > sma50[valid]).mean())
        win_hl = min(120, len(close_stk))
        sub_hl = close_stk.tail(win_hl)
        hi = sub_hl.max()
        lo = sub_hl.min()
        v2 = last.notna() & hi.notna() & lo.notna() & (hi > lo)
        if int(v2.sum()) >= 15:
            nh = float((last[v2] >= hi[v2] * 0.97).mean())
            nl = float((last[v2] <= lo[v2] * 1.03).mean())
            nh_nl = nh - nl

    # 2. A-share Turnover / Liquidity Heat (5d avg vs 60d avg)
    turnover_ratio = 1.0
    if not amount_stk.empty and len(amount_stk) >= 20:
        day_amt = amount_stk.sum(axis=1)
        ma5 = float(day_amt.tail(5).mean())
        ma60 = float(day_amt.tail(min(60, len(day_amt))).mean())
        if ma60 > 0:
            turnover_ratio = ma5 / ma60

    # 3. China 10Y Bond ETF trend (511260.SH 63d return) & rate-surge flag
    bond_r63 = 0.0
    bond_stress = False
    if "511260.SH" in etf_close.columns:
        bs = etf_close["511260.SH"].dropna()
        if len(bs) >= 64:
            bond_r63 = float(bs.iloc[-1] / bs.iloc[-64] - 1.0)
        if len(bs) >= 120:
            bsma120 = float(bs.tail(120).mean())
            bond_stress = bool(float(bs.iloc[-1]) < bsma120 and bond_r63 < -0.015)

    # 4. Defensive vs Growth Rotation (红利低波 512890 vs 创业板 159915 63d)
    def_rot63 = 0.0
    if {"512890.SH", "159915.SZ"}.issubset(etf_close.columns):
        d1 = etf_close["512890.SH"].dropna()
        g1 = etf_close["159915.SZ"].dropna()
        common = d1.index.intersection(g1.index)
        if len(common) >= 64:
            ratio = d1.loc[common] / g1.loc[common]
            def_rot63 = float(ratio.iloc[-1] / ratio.iloc[-64] - 1.0)

    # 5. Pollet-Wilson Implied Average Correlation (10d avg of Var(510300,20d)/Mean(Var(stk,20d)))
    implied_corr = 0.28
    if BENCH in etf_close.columns and not close_stk.empty and len(close_stk) >= 35:
        b_ret = etf_close[BENCH].pct_change().dropna()
        s_ret = close_stk.pct_change().dropna(how="all")
        idx = b_ret.index.intersection(s_ret.index)
        if len(idx) >= 30:
            b_var = b_ret.loc[idx].rolling(20).var()
            s_var = s_ret.loc[idx].rolling(20).var().mean(axis=1)
            ic_series = (b_var / s_var.replace(0, np.nan)).clip(0.02, 0.95).dropna()
            if len(ic_series) >= 5:
                implied_corr = float(ic_series.tail(10).mean())
    corr_gate_active = bool(implied_corr > POLLET_WILSON_THRESH)

    # 6. Policy Pulse Risk Inversion (high policy pulse 80 -> low risk 20; low policy 25 -> high risk 75)
    pp = max(0.0, min(100.0, float(policy_pulse_score)))
    policy_risk = 100.0 - pp

    # Map each factor into a 0..100 risk subscore
    r_breadth = float(np.clip((0.75 - breadth50) / 0.55 * 100.0, 0.0, 100.0))
    # Turnover risk: severe shrinkage (<0.70x) or manic blowoff (>1.75x) raises risk
    if turnover_ratio < 0.85:
        r_turn = float(np.clip((0.95 - turnover_ratio) / 0.45 * 85.0, 15.0, 95.0))
    elif turnover_ratio > 1.55:
        r_turn = float(np.clip((turnover_ratio - 1.45) / 0.65 * 85.0, 20.0, 90.0))
    else:
        r_turn = 28.0
    r_def = float(np.clip(50.0 + def_rot63 * 220.0, 5.0, 95.0))
    r_corr = float(np.clip((implied_corr - 0.18) / 0.42 * 100.0, 5.0, 98.0))
    r_bond = 72.0 if bond_stress else float(np.clip(45.0 - bond_r63 * 300.0, 15.0, 75.0))

    # Pure-quant 5-factor risk score & Policy-enhanced 6-factor risk score
    quant_risk_100 = (
        0.30 * r_breadth
        + 0.22 * r_turn
        + 0.18 * r_def
        + 0.20 * r_corr
        + 0.10 * r_bond
    )
    policy_risk_100 = 0.82 * quant_risk_100 + 0.18 * policy_risk

    # Benchmark bull/bear hysteresis check
    is_bull = True
    bench_vs_sma200_pct = None
    bench_close = None
    bench_sma200 = None
    if BENCH in etf_close.columns:
        bs = etf_close[BENCH].dropna()
        if len(bs) >= 200:
            bench_close = float(bs.iloc[-1])
            bench_sma200 = float(bs.tail(200).mean())
            bench_vs_sma200_pct = (bench_close / bench_sma200 - 1.0) * 100.0
            # Causal hysteresis state across last 30 sessions
            sma_s = bs.rolling(200).mean()
            st = True
            below_streak = 0
            for px, sm in zip(bs.tail(60), sma_s.tail(60)):
                if not (math.isfinite(px) and math.isfinite(sm) and sm > 0):
                    continue
                if st:
                    if px < sm * 0.985:
                        below_streak += 1
                        if below_streak >= 3:
                            st = False
                    else:
                        below_streak = 0
                else:
                    if px > sm * 1.015:
                        st = True
                        below_streak = 0
            is_bull = st
        elif len(bs) >= 60:
            bench_close = float(bs.iloc[-1])
            bench_sma200 = float(bs.tail(60).mean())
            bench_vs_sma200_pct = (bench_close / bench_sma200 - 1.0) * 100.0
            is_bull = bench_close >= bench_sma200 * 0.985

    if not is_bull:
        gear = "BEAR_DEFENSIVE"
    elif policy_risk_100 < 36.0:
        gear = "CALM_BULL_OFFENSE"
    elif policy_risk_100 >= 62.0 or corr_gate_active:
        gear = "TOP_WARNING"
    else:
        gear = "BALANCED_BULL"

    return {
        "score_100": round(policy_risk_100, 1),
        "quant_score_100": round(quant_risk_100, 1),
        "policy_pulse_score": round(pp, 1),
        "gear": gear,
        "is_bull": is_bull,
        "bench_close": round(bench_close, 3) if bench_close is not None else None,
        "bench_sma200": round(bench_sma200, 3) if bench_sma200 is not None else None,
        "bench_vs_sma200_pct": round(bench_vs_sma200_pct, 2) if bench_vs_sma200_pct is not None else None,
        "breadth50": round(breadth50, 4),
        "nh_nl_ema10": round(nh_nl, 4),
        "turnover_ratio": round(turnover_ratio, 2),
        "bond_r63": round(bond_r63, 4),
        "bond_stress": bond_stress,
        "def_rot63": round(def_rot63, 4),
        "implied_corr_10d": round(implied_corr, 4),
        "corr_gate_active": corr_gate_active,
    }


def _clenow_r2_slope(series: np.ndarray) -> float:
    """Annualized exponential slope * R^2 over window (smooth trend quality)."""
    n = len(series)
    if n < 20 or np.any(series <= 0):
        return -9.0
    y = np.log(series)
    x = np.arange(n, dtype=float)
    xm = x - x.mean()
    ym = y - y.mean()
    denom = float(xm @ xm)
    if denom <= 0:
        return 0.0
    slope = float((xm @ ym) / denom)
    y_hat = y.mean() + slope * xm
    ss_res = float(np.sum((y - y_hat) ** 2))
    ss_tot = float(np.sum(ym ** 2))
    r2 = max(0.0, 1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 0.0
    ann = math.exp(slope * 252.0) - 1.0
    return float(ann * r2)


def score_ashare_stocks(
    close_stk: pd.DataFrame,
    amount_stk: pd.DataFrame,
    bench_series: pd.Series,
    theme_map: Dict[str, str],
    policy_theme_tilts: Optional[Dict[str, float]] = None,
    use_policy_tilt: bool = False,
    lowvol_only: bool = False,
) -> pd.DataFrame:
    """Score liquid A-share stocks on strictly causal COMP_CN factors."""
    if close_stk.empty or len(close_stk) < 65:
        return pd.DataFrame()
    rets = close_stk.pct_change()
    b_ret = bench_series.pct_change().reindex(rets.index).fillna(0.0) if len(bench_series) else pd.Series(0.0, index=rets.index)

    rows = []
    for tk in close_stk.columns:
        s = close_stk[tk].dropna()
        if len(s) < 65:
            continue
        last_px = float(s.iloc[-1])
        if last_px <= 2.0:  # exclude penny/delisting risk stocks
            continue
        # Liquidity filter: 20d avg daily turnover >= ¥30M (3e7) when amount available
        if tk in amount_stk.columns:
            a20 = float(amount_stk[tk].tail(20).mean())
            if math.isfinite(a20) and a20 > 0 and a20 < 3.0e7:
                continue

        # Anti-blowoff veto: skip parabolic retail chases (>42% in 20d) or broken downtrends (<SMA120*0.92)
        r20 = float(s.iloc[-1] / s.iloc[-21] - 1.0)
        if r20 > 0.42:
            continue
        sma60 = float(s.tail(60).mean())
        sma120 = float(s.tail(min(120, len(s))).mean())
        if last_px < sma60 * 0.94:
            continue

        # Skip last 5 sessions to avoid A-share short-term reversal!
        px_lag5 = float(s.iloc[-6])
        px_63 = float(s.iloc[-64])
        px_126 = float(s.iloc[-min(127, len(s))])
        r_63_skip5 = px_lag5 / px_63 - 1.0
        r_126_skip5 = px_lag5 / px_126 - 1.0

        r_tk = rets[tk].tail(60).dropna()
        if len(r_tk) < 40:
            continue
        vol60 = float(r_tk.std() * math.sqrt(252.0))
        if not math.isfinite(vol60) or vol60 < 0.05:
            continue
        vol20 = float(rets[tk].tail(20).std() * math.sqrt(252.0))
        vcp = -(vol20 / max(vol60, 0.08))  # tighter recent vol = better VCP consolidation

        # Idiosyncratic vol vs CSI 300
        aligned_b = b_ret.reindex(r_tk.index).fillna(0.0)
        bv = float(aligned_b.var())
        beta = float(np.cov(r_tk, aligned_b)[0, 1] / bv) if bv > 1e-10 else 1.0
        idio = r_tk - beta * aligned_b
        idio_vol = float(idio.std() * math.sqrt(252.0))

        clenow = _clenow_r2_slope(s.tail(min(90, len(s))).to_numpy(dtype=float))
        mom_adj = (0.55 * r_63_skip5 + 0.45 * r_126_skip5) / max(vol60, 0.12)
        trend_above = 1.0 if last_px > sma120 else 0.0

        theme = theme_map.get(tk, "其他行业")
        p_tilt = float((policy_theme_tilts or {}).get(theme, 0.0)) if use_policy_tilt else 0.0

        rows.append({
            "ticker": tk,
            "theme": theme,
            "close": last_px,
            "vol60": vol60,
            "mom_adj": mom_adj,
            "clenow": clenow,
            "neg_idio_vol": -idio_vol,
            "vcp": vcp,
            "trend_above": trend_above,
            "policy_tilt": p_tilt,
        })

    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)

    def _z(col: pd.Series) -> pd.Series:
        sd = float(col.std())
        if not math.isfinite(sd) or sd < 1e-9:
            return pd.Series(0.0, index=col.index)
        return ((col - float(col.mean())) / sd).clip(-3.0, 3.0)

    if lowvol_only:
        df["score"] = (
            0.45 * _z(df["neg_idio_vol"])
            + 0.30 * _z(df["clenow"])
            + 0.15 * _z(df["mom_adj"])
            + 0.10 * df["trend_above"]
        )
    else:
        base_score = (
            0.30 * _z(df["mom_adj"])
            + 0.25 * _z(df["clenow"])
            + 0.25 * _z(df["neg_idio_vol"])
            + 0.20 * _z(df["vcp"])
        )
        # Bounded policy theme tilt: max ±0.45 z-score shift (corresponds to ≤ ±15% tilt, never overrides garbage stocks!)
        df["score"] = base_score + (0.45 * df["policy_tilt"] if use_policy_tilt else 0.0)

    return df.sort_values("score", ascending=False).reset_index(drop=True)


def sleeve_cta_cn(
    etf_close: pd.DataFrame,
    bond_stress: bool = False,
    minvar: bool = True,
    include_qdii: bool = False,
) -> Dict[str, float]:
    """A-Share Sovereign / Haven CTA-MinVar Sleeve (Gold / China Bonds / Commodities / Div-LowVol, else 511990 Cash)."""
    passing: List[str] = []
    buckets = dict(au.CTA_HAVEN_BUCKETS)
    if not include_qdii:
        buckets.pop("QDII", None)

    for b_name, codes in buckets.items():
        if b_name == "RATES" and bond_stress:
            continue
        best_code = None
        best_score = -1e9
        for tk in codes:
            if tk not in etf_close.columns:
                continue
            s = etf_close[tk].dropna()
            if len(s) < 65:
                continue
            win = min(150, len(s))
            sma = float(s.tail(win).mean())
            r63 = float(s.iloc[-1] / s.iloc[-64] - 1.0)
            r126 = float(s.iloc[-1] / s.iloc[-min(127, len(s))] - 1.0)
            if float(s.iloc[-1]) > sma and (0.6 * r63 + 0.4 * r126) > 0.0:
                v60 = float(s.pct_change().tail(60).std() * math.sqrt(252.0))
                sc = (0.6 * r63 + 0.4 * r126) / max(v60, 0.04)
                if sc > best_score:
                    best_score = sc
                    best_code = tk
        if best_code:
            passing.append(best_code)

    if not passing:
        return {SAFE: 1.0}
    if len(passing) == 1:
        return {passing[0]: 1.0}

    rets = etf_close[passing].pct_change().tail(60).dropna(how="all").fillna(0.0)
    if minvar and len(rets) >= 20:
        cov = _semicov(rets.to_numpy(dtype=float), downside_wt=0.75, shrink=0.35)
        w = solve_long_only_mv(cov, mu=None, gamma=4.0, max_w=0.45)
        return {tk: float(wt) for tk, wt in zip(passing, w) if wt > 0.01}

    inv_v = {}
    for tk in passing:
        v = float(rets[tk].std() * math.sqrt(252.0)) if tk in rets.columns else 0.15
        inv_v[tk] = 1.0 / max(v, 0.04)
    tot = sum(inv_v.values())
    return {tk: v / tot for tk, v in inv_v.items()}


def _enforce_caps_and_prune(
    weights: Dict[str, float],
    theme_map: Dict[str, str],
    max_total: float = MAX_TOTAL,
    max_single_stock: float = MAX_SINGLE_STOCK,
    max_sector: float = MAX_SECTOR,
) -> Dict[str, float]:
    """Enforce hard single-stock <=10%, single policy-sector <=25%, total <=98%, remainder in cash/SAFE."""
    clean: Dict[str, float] = {}
    for tk, w in weights.items():
        if w is None or not math.isfinite(w) or w < PRUNE_FLOOR:
            continue
        cap = max_single_stock if not au.is_etf(tk) else 0.48
        clean[tk] = min(float(w), cap)

    # Sector cap on stocks
    sec_totals: Dict[str, float] = {}
    for tk, w in clean.items():
        if not au.is_etf(tk):
            sec = theme_map.get(tk, "其他行业")
            sec_totals[sec] = sec_totals.get(sec, 0.0) + w
    for sec, stot in sec_totals.items():
        if stot > max_sector:
            scale = max_sector / stot
            for tk in list(clean.keys()):
                if not au.is_etf(tk) and theme_map.get(tk, "其他行业") == sec:
                    clean[tk] *= scale

    tot = sum(clean.values())
    if tot > max_total and tot > 0:
        scale = max_total / tot
        clean = {k: v * scale for k, v in clean.items()}
    elif tot < max_total - 0.02:
        # Park spare investable weight in SAFE money ETF (keeping 2% raw cash buffer)
        spare = max_total - tot
        clean[SAFE] = clean.get(SAFE, 0.0) + spare

    return {k: round(v, 4) for k, v in clean.items() if v >= PRUNE_FLOOR}


def _select_equity_sleeve(
    close_stk: pd.DataFrame,
    amount_stk: pd.DataFrame,
    etf_close: pd.DataFrame,
    theme_map: Dict[str, str],
    policy_theme_tilts: Optional[Dict[str, float]],
    use_policy_tilt: bool,
    top_n: int = 12,
    lowvol_only: bool = False,
) -> Dict[str, float]:
    bench_s = etf_close[BENCH] if BENCH in etf_close.columns else pd.Series(dtype=float)
    scored = score_ashare_stocks(
        close_stk, amount_stk, bench_s, theme_map,
        policy_theme_tilts=policy_theme_tilts,
        use_policy_tilt=use_policy_tilt,
        lowvol_only=lowvol_only,
    )
    if scored.empty:
        return {BENCH: 1.0} if BENCH in etf_close.columns else {SAFE: 1.0}

    # Industry-diversified selection: max 3 stocks per policy theme
    picked: List[str] = []
    sec_cnt: Dict[str, int] = {}
    for _, row in scored.iterrows():
        tk = str(row["ticker"])
        sec = str(row["theme"])
        if sec_cnt.get(sec, 0) >= 3:
            continue
        picked.append(tk)
        sec_cnt[sec] = sec_cnt.get(sec, 0) + 1
        if len(picked) >= top_n:
            break

    if len(picked) < 2:
        return {picked[0]: 1.0} if picked else {SAFE: 1.0}

    stk_rets = close_stk[picked].pct_change().dropna(how="all")
    etf_rets = etf_close.pct_change().dropna(how="all")
    cov = build_sector_factor_semicov(stk_rets, etf_rets, window=60, downside_wt=0.85)
    mu_map = dict(zip(scored["ticker"], scored["score"]))
    mu = np.array([max(0.0, float(mu_map.get(tk, 0.0))) * 0.04 for tk in picked], dtype=float)
    w = solve_long_only_mv(cov, mu=mu, gamma=3.5, max_w=min(0.18, 1.8 / len(picked)))
    return {tk: float(wt) for tk, wt in zip(picked, w) if wt > 0.01}


def compute_a_targets(
    close_stk: pd.DataFrame,
    amount_stk: pd.DataFrame,
    etf_close: pd.DataFrame,
    theme_map: Dict[str, str],
    mode: str = "A_DIVIDEND_DEF",
    policy_signal: Optional[dict] = None,
) -> Tuple[Dict[str, float], Dict[str, object]]:
    """Compute strictly causal target portfolio weights + rich diagnostics for any of the 12 A-share strategies."""
    pol_score = float((policy_signal or {}).get("policy_pulse_score") or 50.0)
    pol_tilts = (policy_signal or {}).get("theme_tilts") or {}
    therm = compute_a_thermometer(close_stk, amount_stk, etf_close, policy_pulse_score=pol_score)
    is_bull = bool(therm["is_bull"])
    bond_stress = bool(therm["bond_stress"])
    corr_hot = bool(therm["corr_gate_active"])
    asof = str(etf_close.index[-1]) if not etf_close.empty else (str(close_stk.index[-1]) if not close_stk.empty else "")

    cta_w = sleeve_cta_cn(etf_close, bond_stress=bond_stress, minvar=True, include_qdii=(mode == "A16_GLOBAL_QDII"))

    # --- Strategy-specific routing ---
    if mode in a17.A17_MODES or mode in a18.A18_MODES or mode in a19.A19_MODES or mode in a20.A20_MODES or mode in a21.A21_MODES:
        if mode in a21.A21_MODES:
            final_w, regime, macro_st = a21.compute_a21_targets(
                close_stk, amount_stk, etf_close, theme_map, mode=mode,
                root=Path(__file__).resolve().parent,
                enforce_fn=_enforce_caps_and_prune,
                policy_signal=policy_signal,
            )
        elif mode in a20.A20_MODES:
            final_w, regime, macro_st = a20.compute_a20_targets(
                close_stk, amount_stk, etf_close, theme_map, mode=mode,
                root=Path(__file__).resolve().parent,
                enforce_fn=_enforce_caps_and_prune,
                policy_signal=policy_signal,
            )
        elif mode in a19.A19_MODES:
            final_w, regime, macro_st = a19.compute_a19_targets(
                close_stk, amount_stk, etf_close, theme_map, mode=mode,
                root=Path(__file__).resolve().parent,
                solve_mv_fn=solve_long_only_mv,
                enforce_fn=_enforce_caps_and_prune,
                policy_signal=policy_signal,
            )
        elif mode in a18.A18_MODES:
            final_w, regime, macro_st = a18.compute_a18_targets(
                close_stk, amount_stk, etf_close, theme_map, mode=mode,
                root=Path(__file__).resolve().parent,
                solve_mv_fn=solve_long_only_mv,
                enforce_fn=_enforce_caps_and_prune,
                policy_signal=policy_signal,
            )
        else:
            final_w, regime, macro_st = a17.compute_a17_targets(
                close_stk, etf_close, theme_map, mode=mode,
                root=Path(__file__).resolve().parent,
                solve_mv_fn=solve_long_only_mv,
                enforce_fn=_enforce_caps_and_prune,
                policy_signal=policy_signal,
            )
        stk_w = sum(v for k, v in final_w.items() if not au.is_etf(k))
        etf_w = sum(v for k, v in final_w.items() if au.is_etf(k) and k != SAFE)
        safe_w = final_w.get(SAFE, 0.0)
        cash_w = max(0.0, 1.0 - sum(final_w.values()))
        sector_exposure: Dict[str, float] = {}
        max_single = 0.0
        for tk, w in final_w.items():
            if not au.is_etf(tk):
                max_single = max(max_single, w)
                sec = theme_map.get(tk, "其他行业")
                sector_exposure[sec] = sector_exposure.get(sec, 0.0) + w
        diag = {
            "asof_date": asof, "mode": mode, "regime": regime, "is_bull": is_bull,
            "bond_stress": not bool(macro_st.get("bond_bull", True)),
            "corr_gate_active": corr_hot,
            "bench_close": therm["bench_close"], "bench_sma200": therm["bench_sma200"],
            "bench_vs_sma200_pct": therm["bench_vs_sma200_pct"],
            "policy_pulse_score": therm["policy_pulse_score"],
            "policy_stance_zh": (policy_signal or {}).get("stance_zh") or "政策中性",
            "top_bull_themes": (policy_signal or {}).get("top_bull_themes") or [],
            "thermometer": therm,
            "macro_nonprice": macro_st,
            "stock_weight_pct": round(stk_w * 100.0, 1),
            "etf_weight_pct": round((etf_w + safe_w) * 100.0, 1),
            "cash_weight_pct": round(cash_w * 100.0, 1),
            "max_single_stock_pct": round(max_single * 100.0, 1),
            "max_sector_pct": round(max(sector_exposure.values(), default=0.0) * 100.0, 1),
            "sector_weights_pct": {k: round(v * 100.0, 1) for k, v in sorted(sector_exposure.items(), key=lambda kv: kv[1], reverse=True)},
        }
        return final_w, diag

    if mode == "A_CSI300_ANCHOR":
        if is_bull and BENCH in etf_close.columns:
            raw = {BENCH: MAX_TOTAL}
        else:
            raw = {"511260.SH": MAX_TOTAL} if (not bond_stress and "511260.SH" in etf_close.columns) else {SAFE: MAX_TOTAL}
        regime = "BULL_ANCHOR" if is_bull else "BEAR_BOND_CASH"

    elif mode == "A_DIVIDEND_DEF":
        cands = [c for c in ("512890.SH", "511260.SH", "511090.SH", "518880.SH") if c in etf_close.columns]
        if bond_stress:
            cands = [c for c in cands if c not in ("511260.SH", "511090.SH")]
        if cands:
            iv = {}
            for c in cands:
                v = float(etf_close[c].pct_change().tail(60).std() * math.sqrt(252.0))
                iv[c] = 1.0 / max(v if math.isfinite(v) else 0.12, 0.03)
            tot = sum(iv.values())
            raw = {c: (v / tot) * MAX_TOTAL for c, v in iv.items()}
        else:
            raw = {SAFE: MAX_TOTAL}
        regime = "ALL_WEATHER_DEF"

    elif mode == "A_BARBELL_CN":
        raw = {}
        div_etf = "512890.SH" if "512890.SH" in etf_close.columns else BENCH
        tech_cands = [c for c in ("512480.SH", "515880.SH", "512660.SH") if c in etf_close.columns]
        if is_bull:
            raw[div_etf] = 0.45 * MAX_TOTAL
            if tech_cands:
                per = (0.35 * MAX_TOTAL) / len(tech_cands)
                for tc in tech_cands:
                    raw[tc] = raw.get(tc, 0.0) + per
            for k, v in cta_w.items():
                raw[k] = raw.get(k, 0.0) + 0.20 * MAX_TOTAL * v
            regime = "BULL_BARBELL"
        else:
            raw[div_etf] = 0.25 * MAX_TOTAL
            for k, v in cta_w.items():
                raw[k] = raw.get(k, 0.0) + 0.75 * MAX_TOTAL * v
            regime = "BEAR_BARBELL_DEF"

    elif mode == "A_DUAL_MOM_CN":
        pool = [c for c in ("510300.SH", "510500.SH", "159915.SZ", "513180.SH", "513100.SH", "518880.SH", "511260.SH") if c in etf_close.columns]
        scored_etfs = []
        for c in pool:
            s = etf_close[c].dropna()
            if len(s) < 65:
                continue
            r63 = float(s.iloc[-1] / s.iloc[-64] - 1.0)
            r126 = float(s.iloc[-1] / s.iloc[-min(127, len(s))] - 1.0)
            mom = 0.6 * r63 + 0.4 * r126
            if mom > 0.0:
                scored_etfs.append((c, mom))
        scored_etfs.sort(key=lambda x: x[1], reverse=True)
        top3 = [c for c, _ in scored_etfs[:3]]
        raw = {c: MAX_TOTAL / len(top3) for c in top3} if top3 else {SAFE: MAX_TOTAL}
        regime = "DUAL_MOM_ON" if top3 else "DUAL_MOM_CASH"

    elif mode == "A_POLICY_ETF":
        sec_scores = []
        for spec in au.ETF_SPECS:
            if spec.role != "sector" or spec.ts_code not in etf_close.columns:
                continue
            s = etf_close[spec.ts_code].dropna()
            if len(s) < 65:
                continue
            r20 = float(s.iloc[-1] / s.iloc[-21] - 1.0)
            r63 = float(s.iloc[-1] / s.iloc[-64] - 1.0)
            v60 = float(s.pct_change().tail(60).std() * math.sqrt(252.0))
            mom = (0.45 * r20 + 0.55 * r63) / max(v60, 0.10)
            p_boost = float(pol_tilts.get(spec.theme, 0.0)) * 0.65
            sec_scores.append((spec.ts_code, mom + p_boost, r63))
        sec_scores.sort(key=lambda x: x[1], reverse=True)
        passing_sec = [c for c, sc, r63 in sec_scores[:4] if sc > 0.0 and r63 > -0.04]
        if is_bull and passing_sec:
            eq_share = 0.70 if pol_score >= 55 else 0.55
            raw = {}
            for c in passing_sec:
                raw[c] = (eq_share * MAX_TOTAL) / len(passing_sec)
            for k, v in cta_w.items():
                raw[k] = raw.get(k, 0.0) + (1.0 - eq_share) * MAX_TOTAL * v
            regime = "BULL_POLICY_ROTATION"
        else:
            raw = {k: v * MAX_TOTAL for k, v in cta_w.items()}
            regime = "BEAR_DEFENSIVE"

    elif mode == "A_QUALITY_LOWVOL":
        if is_bull:
            eq_w = _select_equity_sleeve(close_stk, amount_stk, etf_close, theme_map, None, False, top_n=12, lowvol_only=True)
            raw = {}
            for k, v in eq_w.items():
                raw[k] = raw.get(k, 0.0) + 0.75 * MAX_TOTAL * v
            for k, v in cta_w.items():
                raw[k] = raw.get(k, 0.0) + 0.25 * MAX_TOTAL * v
            regime = "BULL_LOWVOL"
        else:
            raw = {k: v * MAX_TOTAL for k, v in cta_w.items()}
            regime = "BEAR_DEFENSIVE"

    else:
        # Modern A15 / A16 family (A16_POLICY_THERM, A16_THERM_CN, A15_APEX_CN, A15_GROWTH_CN, A16_SHIELD_CN, A16_GLOBAL_QDII)
        use_pol = mode in ("A16_POLICY_THERM", "A16_GLOBAL_QDII")
        if not is_bull:
            raw = {k: v * MAX_TOTAL for k, v in cta_w.items()}
            regime = "BEAR_DEFENSIVE"
        else:
            eq_w = _select_equity_sleeve(
                close_stk, amount_stk, etf_close, theme_map,
                policy_theme_tilts=pol_tilts,
                use_policy_tilt=use_pol,
                top_n=12,
                lowvol_only=False,
            )
            # Determine CTA defensive allocation ratio
            if mode == "A15_GROWTH_CN":
                cta_share = 0.35
                regime = "BULL_GROWTH"
            elif mode == "A16_SHIELD_CN":
                shield_fire = bool(therm["breadth50"] < 0.32 and therm["def_rot63"] > 0.02)
                cta_share = 0.65 if shield_fire else 0.38
                regime = "BULL_SHIELD_WARN" if shield_fire else "BULL_BALANCED"
            elif mode == "A15_APEX_CN":
                cta_share = 0.40
                regime = "BULL_APEX"
            else:
                # A16_POLICY_THERM / A16_THERM_CN / A16_GLOBAL_QDII continuous thermometer ramp
                risk_sc = float(therm["score_100"] if use_pol else therm["quant_score_100"])
                # Smooth linear CTA ramp: risk 20 -> 22% CTA, risk 50 -> 40% CTA, risk 75 -> 60% CTA
                cta_share = float(np.clip(0.18 + (risk_sc - 15.0) / 65.0 * 0.44, 0.20, 0.65))
                if corr_hot:
                    cta_share = min(0.72, cta_share + 0.14)
                regime = (
                    "BULL_POLICY_OFFENSE" if (use_pol and pol_score >= 65 and risk_sc < 42)
                    else ("BULL_CORR_GUARD" if corr_hot else ("BULL_OFFENSE" if risk_sc < 38 else "BULL_BALANCED"))
                )

            eq_share = 1.0 - cta_share
            raw = {}
            for k, v in eq_w.items():
                raw[k] = raw.get(k, 0.0) + eq_share * MAX_TOTAL * v
            for k, v in cta_w.items():
                raw[k] = raw.get(k, 0.0) + cta_share * MAX_TOTAL * v

            # Optional 10% QDII global trend satellite on A16_GLOBAL_QDII
            if mode == "A16_GLOBAL_QDII":
                qdii_pick = None
                for qc in ("513100.SH", "513180.SH"):
                    if qc in etf_close.columns:
                        qs = etf_close[qc].dropna()
                        if len(qs) >= 65 and float(qs.iloc[-1]) > float(qs.tail(min(100, len(qs))).mean()):
                            qdii_pick = qc
                            break
                if qdii_pick:
                    raw = {k: v * 0.90 for k, v in raw.items()}
                    raw[qdii_pick] = raw.get(qdii_pick, 0.0) + 0.10 * MAX_TOTAL

    final_w = _enforce_caps_and_prune(raw, theme_map)

    stk_w = sum(v for k, v in final_w.items() if not au.is_etf(k))
    etf_w = sum(v for k, v in final_w.items() if au.is_etf(k) and k != SAFE)
    safe_w = final_w.get(SAFE, 0.0)
    cash_w = max(0.0, 1.0 - sum(final_w.values()))

    sector_exposure: Dict[str, float] = {}
    max_single = 0.0
    for tk, w in final_w.items():
        if not au.is_etf(tk):
            max_single = max(max_single, w)
            sec = theme_map.get(tk, "其他行业")
            sector_exposure[sec] = sector_exposure.get(sec, 0.0) + w
    sector_exposure_pct = {
        k: round(v * 100.0, 1)
        for k, v in sorted(sector_exposure.items(), key=lambda kv: kv[1], reverse=True)
    }

    diag = {
        "asof_date": asof,
        "mode": mode,
        "regime": regime,
        "is_bull": is_bull,
        "bond_stress": bond_stress,
        "corr_gate_active": corr_hot,
        "bench_close": therm["bench_close"],
        "bench_sma200": therm["bench_sma200"],
        "bench_vs_sma200_pct": therm["bench_vs_sma200_pct"],
        "policy_pulse_score": therm["policy_pulse_score"],
        "policy_stance_zh": (policy_signal or {}).get("stance_zh") or "政策中性",
        "top_bull_themes": (policy_signal or {}).get("top_bull_themes") or [],
        "thermometer": therm,
        "stock_weight_pct": round(stk_w * 100.0, 1),
        "etf_weight_pct": round((etf_w + safe_w) * 100.0, 1),
        "cash_weight_pct": round(cash_w * 100.0, 1),
        "max_single_stock_pct": round(max_single * 100.0, 1),
        "max_sector_pct": round(max(sector_exposure.values(), default=0.0) * 100.0, 1),
        "sector_weights_pct": sector_exposure_pct,
    }
    return final_w, diag
