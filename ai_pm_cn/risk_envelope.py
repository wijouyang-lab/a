#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""10-Rule Unbypassable Deterministic A-Share Risk Envelope & <think>-Safe JSON Extractor.

Architecture:
  - AI models act strictly as advisory CIOs proposing `target_weights`.
  - This deterministic code layer enforces 10 hard A-share guardrails that NO LLM can bypass:
      R1. Emergency Halt Kill-Switch check (`ai_halt_state_cn.json`) -> auto-fallback to active strategy
      R2. Confidence floor (`confidence < 0.60`) -> auto-fallback to baseline `A20_STK_ALLWEATHER_55`
      R3. Allowed Universe Lock (only known A-share stocks & approved RMB ETFs)
      R4. Forbidden Securities Filter (blocks ST/*ST/退市/北交所BJ/未知代码)
      R5. QDII Bubble Guardrail (blocks new buys of QDII ETFs with live premium >= +8.0%)
      R6. 100-Share Lot Affordability Check (blocks unaffordable high-price stocks like Maotai on ¥500k)
      R7. Single-Stock Cap (`<= 10.0%`) & Single-ETF Cap (`<= 35.0%`)
      R8. Single-Industry Exposure Cap (`<= 25.0%` across non-ETF stocks)
      R9. Zero-Leverage & Cash Buffer (`sum(weights) <= 0.98`, strictly 1.0x, no negative/short weights)
      R10. Crash Buy-Freeze & Single-Day Turnover Cap (freezes new risk buys if CSI300 1D <= -4.0%;
           caps 1-way turnover vs baseline at 35% unless explicit risk-off)
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
HALT_STATE_FILE = ROOT / "ai_halt_state_cn.json"

DEFENSIVE_CN_ETFS: Set[str] = {"511090.SH", "511260.SH", "511010.SH", "511990.SH", "518880.SH"}
MAX_TOTAL_EXPOSURE = 0.98
MAX_SINGLE_STOCK = 0.10
MAX_SINGLE_ETF = 0.35
MAX_SINGLE_SECTOR = 0.25
MIN_CONFIDENCE = 0.60
MAX_TURNOVER_ONEWAY = 0.35
CRASH_FREEZE_CSI300_PCT = -4.0
QDII_BUBBLE_PCT = 8.0


@dataclass
class AIDecisionProposalCN:
    asof_date: str
    mode: str
    target_weights: Dict[str, float]
    confidence: float
    thesis: str = ""
    invalidation: str = ""
    vetoed_tickers: List[str] = field(default_factory=list)
    model_id: str = "external_web_ai"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RiskVerdictCN:
    passed: bool
    fallback_triggered: bool
    rules_checked: int
    violations: List[str]
    adjustments: List[str]
    final_weights: Dict[str, float]
    gross_exposure_pct: float
    turnover_oneway_pct: float
    confidence: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _try_parse_json_dict(candidate: str) -> Optional[Dict[str, Any]]:
    for txt in (
        candidate,
        re.sub(r",\s*([}\]])", r"\1", candidate),
    ):
        try:
            obj = json.loads(txt)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Robustly extract a JSON object from messy LLM replies (strips <think> blocks, fences & trailing commas)."""
    if not raw_text or not isinstance(raw_text, str):
        return None
    # Strip DeepSeek-R1 / reasoning <think>...</think> blocks (including multiple or unclosed leading blocks)
    cleaned = re.sub(r"(?is)<think>.*?</think>", "", raw_text)
    if re.search(r"(?i)<think>", cleaned) and "</think>" not in cleaned.lower():
        # Unclosed <think>: keep content after the last code fence or top-level JSON brace if present
        m_fence = list(re.finditer(r"```(?:json)?\s*\{", cleaned, flags=re.I))
        if m_fence:
            cleaned = cleaned[m_fence[-1].start():]
        else:
            cleaned = re.sub(r"(?i)<think>", "", cleaned)
    cleaned = cleaned.strip()

    # Try fenced JSON blocks first (preferring the last valid dict block if multiple exist)
    fenced_hits: List[Dict[str, Any]] = []
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S | re.I):
        obj = _try_parse_json_dict(m.group(1))
        if obj is not None:
            fenced_hits.append(obj)
    if fenced_hits:
        for obj in reversed(fenced_hits):
            if "target_weights" in obj or "mode" in obj:
                return obj
        return fenced_hits[-1]

    # Fallback: scan ALL balanced brace blocks so noisy "{note}" prefixes don't break parsing
    candidates: List[Dict[str, Any]] = []
    n = len(cleaned)
    pos = 0
    while pos < n:
        start = cleaned.find("{", pos)
        if start < 0:
            break
        depth = 0
        in_str = False
        esc = False
        matched_end = -1
        for idx in range(start, n):
            ch = cleaned[idx]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        matched_end = idx
                        break
        if matched_end > start:
            obj = _try_parse_json_dict(cleaned[start : matched_end + 1])
            if obj is not None:
                candidates.append(obj)
            pos = matched_end + 1
        else:
            pos = start + 1

    if candidates:
        for obj in reversed(candidates):
            if "target_weights" in obj or "mode" in obj:
                return obj
        return candidates[-1]
    return None


def is_ai_halted(halt_file: Path = HALT_STATE_FILE) -> Tuple[bool, str]:
    """Check whether emergency halt kill-switch is currently engaged."""
    if not halt_file.exists():
        return False, ""
    try:
        st = json.loads(halt_file.read_text(encoding="utf-8"))
        if bool(st.get("ai_halted")) or bool(st.get("all_halted")):
            return True, str(st.get("reason") or "人工触发一键红色急停")
    except Exception:
        pass
    return False, ""


def _is_forbidden_cn_ticker(ticker: str, name: str = "") -> Optional[str]:
    tk = str(ticker or "").upper().strip()
    nm = str(name or "").upper()
    if tk.endswith(".BJ") or tk.startswith(("8", "4", "92")) and not tk.endswith((".SH", ".SZ")):
        return f"R4 禁止北交所/非沪深代码: {tk}"
    if "ST" in nm or "退" in nm:
        return f"R4 禁止 ST/*ST/退市整理标的: {tk}({name})"
    if not re.match(r"^\d{6}\.(SH|SZ)$", tk):
        return f"R4 非法 A 股代码格式: {tk}"
    return None


def evaluate_ai_proposal_cn(
    proposal: AIDecisionProposalCN,
    baseline_weights: Dict[str, float],
    allowed_universe: Set[str],
    sector_map: Dict[str, str],
    etf_set: Set[str],
    name_map: Optional[Dict[str, str]] = None,
    price_map: Optional[Dict[str, float]] = None,
    etf_premium_map: Optional[Dict[str, float]] = None,
    equity_cny: float = 500000.0,
    csi300_1d_pct: Optional[float] = None,
    halt_file: Path = HALT_STATE_FILE,
) -> RiskVerdictCN:
    """Enforce all 10 hard A-share risk rules deterministically."""
    name_map = name_map or {}
    price_map = price_map or {}
    etf_premium_map = etf_premium_map or {}
    base_clean = {k.upper(): float(v) for k, v in (baseline_weights or {}).items() if float(v) > 1e-6}

    violations: List[str] = []
    adjustments: List[str] = []

    # R1: Emergency Halt Kill-Switch
    halted, halt_reason = is_ai_halted(halt_file)
    if halted:
        violations.append(f"R1 紧急熔断生效中（{halt_reason}），强制回退主策略")
        return RiskVerdictCN(
            passed=False,
            fallback_triggered=True,
            rules_checked=10,
            violations=violations,
            adjustments=["已自动回退至冻结主策略权重"],
            final_weights=base_clean,
            gross_exposure_pct=round(sum(base_clean.values()) * 100.0, 2),
            turnover_oneway_pct=0.0,
            confidence=round(float(proposal.confidence or 0.0), 3),
        )

    # R2: Confidence Floor
    conf = float(proposal.confidence) if math.isfinite(float(proposal.confidence or 0.0)) else 0.0
    if conf < MIN_CONFIDENCE:
        violations.append(f"R2 置信度过低 ({conf:.2f} < {MIN_CONFIDENCE:.2f})，自动回退主策略")
        return RiskVerdictCN(
            passed=False,
            fallback_triggered=True,
            rules_checked=10,
            violations=violations,
            adjustments=["置信度不足，维持主策略仓位"],
            final_weights=base_clean,
            gross_exposure_pct=round(sum(base_clean.values()) * 100.0, 2),
            turnover_oneway_pct=0.0,
            confidence=round(conf, 3),
        )

    # R3, R4, R5, R6, R7: Per-ticker screening & hard caps
    w_out: Dict[str, float] = {}
    for raw_tk, raw_w in (proposal.target_weights or {}).items():
        tk = str(raw_tk).upper().strip()
        try:
            wv = float(raw_w)
        except Exception:
            violations.append(f"R9 非法权重数值: {tk}={raw_w}")
            continue
        if not math.isfinite(wv) or wv < 0:
            violations.append(f"R9 禁止做空/负权重: {tk}={wv}")
            continue
        if wv <= 1e-6:
            continue

        # R4: Forbidden ticker check
        f_err = _is_forbidden_cn_ticker(tk, name_map.get(tk, ""))
        if f_err:
            violations.append(f_err)
            continue

        # R3: Allowed universe lock
        if allowed_universe and tk not in allowed_universe and tk not in base_clean:
            violations.append(f"R3 标的 {tk} 不在允许池内，已剔除")
            continue

        is_etf = tk in etf_set or tk in DEFENSIVE_CN_ETFS

        # R5: QDII >= +8% extreme bubble new-buy block
        prem = etf_premium_map.get(tk)
        if is_etf and prem is not None and prem >= QDII_BUBBLE_PCT and tk not in base_clean:
            violations.append(f"R5 拦截高溢价 QDII 新买: {tk} 实时溢价 +{prem:.2f}% (≥+{QDII_BUBBLE_PCT:.0f}%)")
            w_out["511090.SH"] = w_out.get("511090.SH", 0.0) + wv * 0.5
            w_out["518880.SH"] = w_out.get("518880.SH", 0.0) + wv * 0.5
            adjustments.append(f"{tk}({wv*100:.1f}%) 已按溢价护栏暂泊 30年国债+黄金")
            continue

        # R10a: Crash Buy-Freeze (if CSI300 1D <= -4.0%, forbid increasing non-defensive risk assets)
        if csi300_1d_pct is not None and csi300_1d_pct <= CRASH_FREEZE_CSI300_PCT:
            if (tk not in DEFENSIVE_CN_ETFS) and wv > base_clean.get(tk, 0.0) + 1e-4:
                violations.append(f"R10 大盘暴跌熔断 (沪深300 {csi300_1d_pct:.2f}%): 冻结加仓 {tk}")
                wv = base_clean.get(tk, 0.0)
                if wv <= 1e-6:
                    continue

        # R7: Single-stock (<=10%) / Single-ETF (<=35%) hard cap
        cap = MAX_SINGLE_ETF if is_etf else MAX_SINGLE_STOCK
        if wv > cap + 1e-6:
            adjustments.append(f"R7 截断单标的上限: {tk} {wv*100:.1f}% -> {cap*100:.0f}%")
            wv = cap

        # R6: 100-share lot affordability check for new stock buys
        if (not is_etf) and (tk not in base_clean) and equity_cny > 0:
            px = price_map.get(tk)
            if px is not None and px > 0 and (100.0 * px) > (equity_cny * wv):
                violations.append(f"R6 单手门槛拦截: {tk} 1手约¥{100.0*px:,.0f} 超出目标预算¥{equity_cny*wv:,.0f}")
                continue

        w_out[tk] = w_out.get(tk, 0.0) + wv

    if not w_out:
        violations.append("R3 过滤后无有效标的，自动回退主策略")
        return RiskVerdictCN(
            passed=False,
            fallback_triggered=True,
            rules_checked=10,
            violations=violations,
            adjustments=["无合法目标仓位，维持主策略"],
            final_weights=base_clean,
            gross_exposure_pct=round(sum(base_clean.values()) * 100.0, 2),
            turnover_oneway_pct=0.0,
            confidence=round(conf, 3),
        )

    # R8: Single-sector cap (<=25% across non-ETF stocks)
    sec_totals: Dict[str, List[str]] = {}
    for tk in w_out:
        if tk not in etf_set and tk not in DEFENSIVE_CN_ETFS:
            sec = sector_map.get(tk, "其他")
            sec_totals.setdefault(sec, []).append(tk)
    for sec, tks in sec_totals.items():
        sw = sum(w_out[t] for t in tks)
        if sw > MAX_SINGLE_SECTOR + 1e-6:
            scale = MAX_SINGLE_SECTOR / sw
            for t in tks:
                w_out[t] *= scale
            adjustments.append(f"R8 行业集中度压降: {sec} {sw*100:.1f}% -> {MAX_SINGLE_SECTOR*100:.0f}%")

    # R9: Zero-leverage & 2% cash buffer (sum <= 0.98)
    tot = sum(w_out.values())
    if tot > MAX_TOTAL_EXPOSURE + 1e-6:
        scale = MAX_TOTAL_EXPOSURE / tot
        w_out = {k: v * scale for k, v in w_out.items()}
        adjustments.append(f"R9 零杠杆等比缩放: 总仓位 {tot*100:.1f}% -> {MAX_TOTAL_EXPOSURE*100:.0f}%")

    # R10b: Single-day one-way turnover cap (<= 35% unless defensive shift)
    all_tks = set(base_clean.keys()) | set(w_out.keys())
    to_oneway = 0.5 * sum(abs(w_out.get(t, 0.0) - base_clean.get(t, 0.0)) for t in all_tks)
    defensive_after = sum(w_out.get(t, 0.0) for t in DEFENSIVE_CN_ETFS)
    defensive_before = sum(base_clean.get(t, 0.0) for t in DEFENSIVE_CN_ETFS)
    is_risk_off_shift = (defensive_after - defensive_before) >= 0.15
    if to_oneway > MAX_TURNOVER_ONEWAY + 1e-6 and not is_risk_off_shift:
        blend = MAX_TURNOVER_ONEWAY / to_oneway
        blended: Dict[str, float] = {}
        for t in all_tks:
            nv = base_clean.get(t, 0.0) + blend * (w_out.get(t, 0.0) - base_clean.get(t, 0.0))
            if nv > 1e-4:
                blended[t] = nv
        w_out = blended
        adjustments.append(f"R10 单日换手限速: 原单边换手 {to_oneway*100:.1f}% 压降至 {MAX_TURNOVER_ONEWAY*100:.0f}%")
        to_oneway = 0.5 * sum(abs(w_out.get(t, 0.0) - base_clean.get(t, 0.0)) for t in set(base_clean) | set(w_out))

    w_final = {k: round(v, 4) for k, v in sorted(w_out.items(), key=lambda kv: -kv[1]) if v > 1e-4}
    return RiskVerdictCN(
        passed=(len(violations) == 0),
        fallback_triggered=False,
        rules_checked=10,
        violations=violations,
        adjustments=adjustments,
        final_weights=w_final,
        gross_exposure_pct=round(sum(w_final.values()) * 100.0, 2),
        turnover_oneway_pct=round(to_oneway * 100.0, 2),
        confidence=round(conf, 3),
    )
