# -*- coding: utf-8 -*-
"""A-share ETF & Stock Universe Definition (Policy-Aware + Macro/Haven ETFs).

Defines:
- Broad Index & Style ETFs (沪深300 / 中证500 / 创业板 / 科创50 / 红利 / 红利低波)
- Macro / Haven / Sovereign / Commodity / QDII ETFs (黄金 / 10Y国债 / 30Y国债 / 货币ETF / 豆粕 / 有色 / 能化 / 纳指 / 恒生科技)
- 10 Policy-Sensitive A-Share Sector ETFs (Barra-like sector factor prior & policy rotation)
- Mapping between Tushare/Shenwan industry names and the 10 policy theme buckets
- Seed liquid A-share leader stocks (fallback when Tushare stock_basic is temporarily unreachable)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Set


@dataclass(frozen=True)
class EtfSpec:
    ts_code: str
    name: str
    role: str           # benchmark | style | haven | bond | commodity | cash | qdii | sector
    theme: str          # policy / sector theme key
    yahoo_symbol: str   # fallback symbol


# Safe cash-parking ETF (T+0 money market ETF, ~1.5%-2% yield, equivalent to US SHY)
SAFE_CASH_ETF = "511990.SH"
BENCHMARK_ETF = "510300.SH"

ETF_SPECS: List[EtfSpec] = [
    # Broad & Style Benchmarks
    EtfSpec("510300.SH", "沪深300ETF", "benchmark", "broad", "510300.SS"),
    EtfSpec("510500.SH", "中证500ETF", "style", "midcap", "510500.SS"),
    EtfSpec("512100.SH", "中证1000ETF", "style", "smallcap", "512100.SS"),
    EtfSpec("159915.SZ", "创业板ETF", "style", "growth", "159915.SZ"),
    EtfSpec("159949.SZ", "创业板50ETF", "style", "growth50", "159949.SZ"),
    EtfSpec("588000.SH", "科创50ETF", "style", "tech_hard", "588000.SS"),
    EtfSpec("510880.SH", "红利ETF", "style", "dividend", "510880.SS"),
    EtfSpec("512890.SH", "红利低波ETF", "style", "dividend_lowvol", "512890.SS"),
    EtfSpec("515080.SH", "中证红利ETF", "style", "dividend_csi", "515080.SS"),
    # Macro / Sovereign Haven / Cash / QDII ETFs
    EtfSpec("518880.SH", "黄金ETF", "haven", "gold", "518880.SS"),
    EtfSpec("511260.SH", "十年国债ETF", "bond", "rates_10y", "511260.SS"),
    EtfSpec("511090.SH", "30年国债ETF", "bond", "rates_30y", "511090.SS"),
    EtfSpec("511010.SH", "国债ETF", "bond", "rates_5y", "511010.SS"),
    EtfSpec("511990.SH", "华宝添益ETF", "cash", "cash", "511990.SS"),
    EtfSpec("511880.SH", "银华日利ETF", "cash", "cash_yh", "511880.SS"),
    EtfSpec("159985.SZ", "豆粕ETF", "commodity", "agri", "159985.SZ"),
    EtfSpec("159980.SZ", "有色ETF", "commodity", "metals", "159980.SZ"),
    EtfSpec("159981.SZ", "能源化工ETF", "commodity", "energy_chem", "159981.SZ"),
    EtfSpec("513100.SH", "纳指ETF", "qdii", "us_tech", "513100.SS"),
    EtfSpec("513110.SH", "纳指100ETF", "qdii", "us_tech", "513110.SS"),
    EtfSpec("513300.SH", "纳斯达克ETF", "qdii", "us_tech", "513300.SS"),
    EtfSpec("159941.SZ", "纳指ETF广发", "qdii", "us_tech", "159941.SZ"),
    EtfSpec("513500.SH", "标普500ETF", "qdii", "us_broad", "513500.SS"),
    EtfSpec("513650.SH", "标普500ETF南方", "qdii", "us_broad", "513650.SS"),
    EtfSpec("159655.SZ", "标普ETF华夏", "qdii", "us_broad", "159655.SZ"),
    EtfSpec("513030.SH", "德国ETF", "qdii", "eu_dax", "513030.SS"),
    EtfSpec("513520.SH", "日经ETF", "qdii", "jp_nikkei", "513520.SS"),
    EtfSpec("513180.SH", "恒生科技ETF", "qdii", "hk_tech", "513180.SS"),
    EtfSpec("513050.SH", "中概互联ETF", "qdii", "hk_internet", "513050.SS"),
    EtfSpec("159920.SZ", "恒生ETF", "qdii", "hk_hsi", "159920.SZ"),
    EtfSpec("510900.SH", "H股ETF", "qdii", "hk_hshare", "510900.SS"),
    EtfSpec("511380.SH", "可转债ETF", "bond", "convertible", "511380.SS"),
    # 10 Policy-Sensitive Sector ETFs (A-share Sector Factor Model)
    EtfSpec("512480.SH", "半导体ETF", "sector", "半导体科技", "512480.SS"),
    EtfSpec("515880.SH", "通信ETF", "sector", "AI算力通信", "515880.SS"),
    EtfSpec("512660.SH", "军工ETF", "sector", "军工国防", "512660.SS"),
    EtfSpec("512010.SH", "医药ETF", "sector", "医药创新", "512010.SS"),
    EtfSpec("512880.SH", "证券ETF", "sector", "资本市场金融", "512880.SS"),
    EtfSpec("512800.SH", "银行ETF", "sector", "高股息中特估", "512800.SS"),
    EtfSpec("159928.SZ", "消费ETF", "sector", "扩内需消费", "159928.SZ"),
    EtfSpec("516160.SH", "新能源ETF", "sector", "新能源双碳", "516160.SS"),
    EtfSpec("515220.SH", "煤炭ETF", "sector", "能源安全红利", "515220.SS"),
    EtfSpec("512400.SH", "有色金属ETF", "sector", "顺周期资源", "512400.SS"),
]

ETF_MAP: Dict[str, EtfSpec] = {e.ts_code: e for e in ETF_SPECS}
ALL_ETF_CODES: Set[str] = set(ETF_MAP.keys())
SECTOR_ETF_CODES: List[str] = [e.ts_code for e in ETF_SPECS if e.role == "sector"]
CTA_HAVEN_BUCKETS: Dict[str, List[str]] = {
    "GOLD": ["518880.SH"],
    "RATES": ["511260.SH", "511090.SH", "511010.SH"],
    "COMMODITY": ["159985.SZ", "159980.SZ", "159981.SZ"],
    "DIV_DEF": ["512890.SH", "510880.SH"],
    "QDII": ["513100.SH"],
}

# Same-index A-share QDII sister ETFs for live low-premium substitution guardrail
QDII_SISTER_GROUPS: Dict[str, List[str]] = {
    "纳斯达克100": ["513100.SH", "513110.SH", "513300.SH", "159941.SZ"],
    "标普500": ["513500.SH", "513650.SH", "159655.SZ"],
}

# Policy theme -> representative sector ETF
POLICY_THEME_TO_ETF: Dict[str, str] = {
    e.theme: e.ts_code for e in ETF_SPECS if e.role == "sector"
}

# Map Tushare/Shenwan industry keywords -> canonical 10 Policy Theme Sector buckets
INDUSTRY_TO_POLICY_THEME: List[tuple[str, List[str]]] = [
    ("半导体科技", ["半导体", "芯片", "集成电路", "元器件", "电子", "光学", "显示", "消费电子", "仪器仪表"]),
    ("AI算力通信", ["通信", "软件", "计算机", "互联网", "IT设备", "电信", "传媒", "云计算", "数据"]),
    ("军工国防", ["军工", "航空", "航天", "船舶", "国防", "卫星"]),
    ("医药创新", ["医药", "制药", "生物", "医疗", "中药", "中成药", "器械", "保健"]),
    ("资本市场金融", ["证券", "保险", "多元金融", "信托", "期货", "金融"]),
    ("高股息中特估", ["银行", "电力", "水务", "铁路", "公路", "港口", "机场", "水运", "航运", "建筑", "基建", "交运", "公用"]),
    ("扩内需消费", ["白酒", "酿酒", "食品", "饮料", "乳制品", "家电", "电器", "零售", "商贸", "旅游", "酒店", "纺织", "服装", "服饰", "汽车", "家居", "农林", "农业", "养殖", "餐饮", "美护", "美容"]),
    ("新能源双碳", ["电气设备", "电池", "光伏", "风电", "储能", "新能源", "电网", "机械", "自动化", "机器人", "环保"]),
    ("能源安全红利", ["煤炭", "石油", "石化", "天然气", "燃气", "油气", "煤化工"]),
    ("顺周期资源", ["有色", "铜", "铝", "黄金", "小金属", "稀土", "化工", "钢铁", "普钢", "特钢", "建材", "玻璃", "矿业", "基础化工"]),
]


def map_industry_to_policy_theme(industry: str) -> str:
    ind = str(industry or "").strip()
    if not ind:
        return "其他行业"
    for theme, keywords in INDUSTRY_TO_POLICY_THEME:
        for kw in keywords:
            if kw in ind:
                return theme
    return "其他行业"


# Curated liquid A-share CSI 300 / leader seed list (80 diversified leaders across all 10 policy themes)
# Used as fallback or fast-bootstrap stock pool when full CSI 300 constituent refresh is unavailable.
SEED_ASHARE_STOCKS: List[tuple[str, str, str]] = [
    # 半导体科技
    ("688981.SH", "中芯国际", "半导体"),
    ("002371.SZ", "北方华创", "半导体"),
    ("688041.SH", "海光信息", "半导体"),
    ("688012.SH", "中微公司", "半导体"),
    ("603501.SH", "韦尔股份", "半导体"),
    ("603986.SH", "兆易创新", "半导体"),
    ("600584.SH", "长电科技", "半导体"),
    ("002475.SZ", "立讯精密", "元器件"),
    # AI算力通信
    ("300308.SZ", "中际旭创", "通信设备"),
    ("300502.SZ", "新易盛", "通信设备"),
    ("601138.SH", "工业富联", "通信设备"),
    ("000063.SZ", "中兴通讯", "通信设备"),
    ("000977.SZ", "浪潮信息", "IT设备"),
    ("603019.SH", "中科曙光", "IT设备"),
    ("002230.SZ", "科大讯飞", "软件服务"),
    ("688111.SH", "金山办公", "软件服务"),
    # 军工国防
    ("600760.SH", "中航沈飞", "航空"),
    ("000768.SZ", "中航西飞", "航空"),
    ("600893.SH", "航发动力", "航空"),
    ("600150.SH", "中国船舶", "船舶"),
    ("002179.SZ", "中航光电", "元器件"),
    ("600118.SH", "中国卫星", "航空"),
    # 医药创新
    ("600276.SH", "恒瑞医药", "化学制药"),
    ("300760.SZ", "迈瑞医疗", "医疗保健"),
    ("603259.SH", "药明康德", "医疗保健"),
    ("000538.SZ", "云南白药", "中成药"),
    ("600436.SH", "片仔癀", "中成药"),
    ("300015.SZ", "爱尔眼科", "医疗保健"),
    ("688271.SH", "联影医疗", "医疗保健"),
    ("002422.SZ", "科伦药业", "化学制药"),
    # 资本市场金融
    ("600030.SH", "中信证券", "证券"),
    ("300059.SZ", "东方财富", "证券"),
    ("601688.SH", "华泰证券", "证券"),
    ("601211.SH", "国泰君安", "证券"),
    ("601318.SH", "中国平安", "保险"),
    ("601601.SH", "中国太保", "保险"),
    ("601628.SH", "中国人寿", "保险"),
    # 高股息中特估
    ("600036.SH", "招商银行", "银行"),
    ("601398.SH", "工商银行", "银行"),
    ("601288.SH", "农业银行", "银行"),
    ("601939.SH", "建设银行", "银行"),
    ("600900.SH", "长江电力", "电力"),
    ("601985.SH", "中国核电", "电力"),
    ("600941.SH", "中国移动", "电信运营"),
    ("601728.SH", "中国电信", "电信运营"),
    ("601668.SH", "中国建筑", "建筑工程"),
    ("601919.SH", "中远海控", "水运"),
    ("601006.SH", "大秦铁路", "铁路"),
    # 扩内需消费
    ("600519.SH", "贵州茅台", "白酒"),
    ("000858.SZ", "五粮液", "白酒"),
    ("000568.SZ", "泸州老窖", "白酒"),
    ("600809.SH", "山西汾酒", "白酒"),
    ("000333.SZ", "美的集团", "家用电器"),
    ("000651.SZ", "格力电器", "家用电器"),
    ("600690.SH", "海尔智家", "家用电器"),
    ("600887.SH", "伊利股份", "乳制品"),
    ("002594.SZ", "比亚迪", "汽车整车"),
    ("601888.SH", "中国中免", "旅游服务"),
    ("002714.SZ", "牧原股份", "农业综合"),
    ("600660.SH", "福耀玻璃", "汽车配件"),
    # 新能源双碳
    ("300750.SZ", "宁德时代", "电气设备"),
    ("300274.SZ", "阳光电源", "电气设备"),
    ("601012.SH", "隆基绿能", "电气设备"),
    ("300124.SZ", "汇川技术", "电气设备"),
    ("600406.SH", "国电南瑞", "电气设备"),
    ("600089.SH", "特变电工", "电气设备"),
    ("300014.SZ", "亿纬锂能", "电气设备"),
    ("600031.SH", "三一重工", "工程机械"),
    # 能源安全红利
    ("601088.SH", "中国神华", "煤炭"),
    ("601225.SH", "陕西煤业", "煤炭"),
    ("600938.SH", "中国海油", "石油开采"),
    ("601857.SH", "中国石油", "石油开采"),
    ("600028.SH", "中国石化", "石油加工"),
    ("601898.SH", "中煤能源", "煤炭"),
    # 顺周期资源
    ("601899.SH", "紫金矿业", "铜"),
    ("603993.SH", "洛阳钼业", "小金属"),
    ("601600.SH", "中国铝业", "铝"),
    ("600547.SH", "山东黄金", "黄金"),
    ("600309.SH", "万华化学", "化工原料"),
    ("600019.SH", "宝钢股份", "普钢"),
]


def is_etf(ts_code: str) -> bool:
    code = str(ts_code or "").strip().upper()
    if code in ALL_ETF_CODES:
        return True
    num = code.split(".")[0]
    return num.startswith(("51", "56", "58", "159"))


def get_asset_name(ts_code: str, stock_meta: Dict[str, dict] | None = None) -> str:
    code = str(ts_code or "").strip().upper()
    if code in ETF_MAP:
        return ETF_MAP[code].name
    if stock_meta and code in stock_meta:
        return str(stock_meta[code].get("name") or code)
    for c, n, _ in SEED_ASHARE_STOCKS:
        if c == code:
            return n
    return code


def get_limit_pct(ts_code: str) -> float:
    """Return daily price limit ratio for A-share execution check (0.10 main board, 0.20 ChiNext/STAR)."""
    code = str(ts_code or "").strip().upper()
    num = code.split(".")[0]
    if num.startswith(("300", "301", "688", "689")):
        return 0.20
    if num.startswith(("8", "4", "92")):
        return 0.30
    return 0.10
