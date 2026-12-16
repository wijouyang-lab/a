# a —— A股全天候量化模拟交易与政策投研工作台

- **在线实时看板（开启 GitHub Pages 后访问）**：https://wijouyang-lab.github.io/a/
- **12 策略对比实验室**：https://wijouyang-lab.github.io/a/strategy_lab.html
- **绩效归因与风控透视**：https://wijouyang-lab.github.io/a/performance.html
- **当前活跃主策略**：**`A16_POLICY_THERM`**（`1.0x` 零杠杆 · 模拟账户 `CN-500000-001` 初始本金 ¥500,000 · 6因子政策+牛熊温度计 + 隐含相关性危机门 + 10政策行业半协方差 + 国债/黄金/红利 CTA-MinVar）

## 核心模块

| 模块 | 职责 | 驱动工作流 |
|---|---|---|
| `quant_price_cn.py` | **Tushare Pro 优先**（自动降级东方财富/Yahoo 零 Key 兜底）拉取 A 股流动性龙头池 + 26 只宽基/避险/政策行业 ETF 日线 | `scan.yml` / `review.yml` |
| `dashboard/fetch_policy_news.py` | 免费抓取 **中国政府网/国务院 + 财联社电报 + 东方财富快讯 + 持仓个股新闻**，输出 0–100 **政策脉冲分** 与 10 大政策行业倾斜向量 | `policy-macro.yml` / `scan.yml` / `review.yml` |
| `dashboard/fetch_macro_cn.py` | 免费抓取中国 **PMI / CPI / PPI / M2 / M1 / LPR / 10Y国债 / 中美利差** + 全球跨市场联动 + A股内部广度与量能热度 | `policy-macro.yml` / `review.yml` |
| `a_strategy_engine.py` | 纯 NumPy 12 策略大脑（零 `sklearn` 依赖）：含 `A16_POLICY_THERM`、纯量化对照组 `A16_THERM_CN`、`A_POLICY_ETF`、`A_DIVIDEND_DEF` 等 | `a_paper_ledger.py` / `shadow_race_cn.py` |
| `a_paper_ledger.py` | 严格因果 `T+1` A股模拟账本（`CN-500000-001`，100股整数手、涨跌停拦截、印花税0.05%卖出/ETF免印花税、佣金万2.5、15bps滑点） | `scan.yml` / `review.yml` |
| `shadow_race_cn.py` | 12 策略每日收盘因果影子赛马（同台对比政策主策略 vs 纯量化对照 vs 沪深300基准） | `review.yml` |
| `scripts/build_attribution_cn.py` | 生成逐月收益热力图、水下回撤曲线、个股止损安全垫透视表 | `review.yml` |

## 外部定时触发建议（全 `workflow_dispatch`，推荐 cron-job.org）

| 工作流 | 建议触发时间（A股交易日 · 北京时间） | 核心职责 |
|---|---|---|
| `policy-macro.yml` | **开盘前 `08:20`**（可选盘后 `18:30`） | 刷完隔夜/清晨重磅政策、中国宏观与 AI 解读，在 09:15 集合竞价前先看政策脉冲 |
| `scan.yml` | **开盘前 `08:40`** | 基于最新政策脉冲更新行情 → `A16_POLICY_THERM` 盘前扫描生成 T+1 挂单 |
| `intraday-quotes.yml` | **盘中每 15 分钟**（`09:30–11:30` & `13:00–15:00`） | 纯标准库调腾讯/新浪免费实时接口（~15秒完成），刷新 6 基准、10 政策行业 ETF 与模拟持仓实时浮盈（绝不盘中下单） |
| `review.yml` | **收盘后 `15:45`**（Tushare 日线落库后） | 更新当日完整收盘价 → 执行 T+1 开盘成交 → 盘后估值与止损扫描 → 12 策略影子赛马 → 绩效归因与周报 → 可选手机推送 |

## 密钥与 API Key 说明

- **必填（你已全部配置在 GitHub Secrets）**：
  - `TUSHARE_TOKEN`：A股日线与复权因子主数据源（即使积分受限，ETF/宏观会自动无缝降级到免费东方财富/Yahoo 接口）。
- **推荐配置（官方 DeepSeek API）**：
  - `DEEPSEEK_API_KEY`：直连 DeepSeek 官方接口 `https://api.deepseek.com`（模型 ID `deepseek-flash`，底层对应最新 `DeepSeek-V4.1-Flash-1214`），用于 AI 政策摘要与宏观情绪中文解读；不配也能用纯规则政策引擎完整运行。
- **完全可选（0 依赖手机提醒，不配则静默跳过）**：
  - `NOTIFY_FEISHU_WEBHOOK` / `NOTIFY_DINGTALK_WEBHOOK` / `NOTIFY_TELEGRAM_BOT_TOKEN` + `NOTIFY_TELEGRAM_CHAT_ID` / `NOTIFY_BARK_URL`。

## 首次上线 2 步指南

1. 在 GitHub 仓库 → **Settings → Pages → Build and deployment**：Source 选择 `Deploy from a branch`，Branch 选择 `main` / `(root)`，保存后即可访问 `https://wijouyang-lab.github.io/a/`。
2. 在 Actions 页面手动点击运行一次 `A股盘后复盘 (review.yml)`，系统将自动通过 `TUSHARE_TOKEN` 拉取近一年半完整 A 股 + 26 只 ETF 日线，生成 12 策略历史回测、实时影子赛马曲线与首轮建仓挂单。
