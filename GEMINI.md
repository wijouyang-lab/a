---
description: Non-negotiable production guardrails for the A-Share Quant & Policy Paper-Trading System (wijouyang-lab/a).
---

# Project Production Rules — A-Share Quant & Policy Terminal (`wijouyang-lab/a`)

1. **Paper-Only Ledger (`CN-500000-001`)**:
   - Strictly paper trading (`initial_capital = 500000.0` CNY, 100-share integer lots). Never connect live execution without explicit authorization.
   - Preserve legacy `trade_history.csv` and `review_history.csv` read-only for archive display.
2. **Zero `sklearn` Dependency & Resilient Data Layer**:
   - Pure NumPy/Pandas quant engine (zero `scikit-learn` dependency).
   - `TUSHARE_TOKEN` primary with automatic free EastMoney/Yahoo fallback so missing Tushare points never break CI.
3. **A-Share Risk Ceiling & Zero Leverage**:
   - Strictly `<= 1.0x` gross exposure (`MAX_TOTAL = 0.98`, 2% cash buffer).
   - Single stock `<= 10%`, single policy-sector `<= 25%`, strictly causal T+1 next-open execution with limit-up/limit-down guard and sell-only 0.05% stamp duty on stocks.
4. **Scientific Policy A/B Control**:
   - Always keep `A16_THERM_CN` (pure-quant, zero policy tilt) and `A_CSI300_ANCHOR` registered in `shadow_race_cn.py` for honest head-to-head comparison against `A16_POLICY_THERM`.
5. **Workflow Integrity**:
   - All production workflows (`scan.yml`, `review.yml`, `policy-macro.yml`) are strictly `workflow_dispatch` (external trigger only).
   - Do **NOT** re-add `.github/workflows/evolve.yml`.
   - Shared concurrency lock `group: ashare-ledger` across all ledger-writing workflows. Never `git push --force` on `main`.
   - AI commentary locked strictly to official DeepSeek API (`DEEPSEEK_API_KEY`, `deepseek-flash` -> `DeepSeek-V4.1-Flash-1214`, zero third-party relays), strictly read-only on policy/macro (never bypasses quant risk rules).
