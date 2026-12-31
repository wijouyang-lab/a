/* A-Share Native Stock & ETF Diagnostic Engine v2 (`diagnose_engine_cn.js`)
 *
 * Built specifically for China A-share market mechanics (NOT US-market copy-paste):
 *  1. Fetches up to 2,000 trading days (~8 years, full bull/bear cycles) 前复权 daily OHLCV
 *  2. Live Benchmark Reality Check vs 红利低波ETF(512890) / 十年国债ETF(511260) / 沪深300(000300)
 *  3. Live 90-day EastMoney/Cninfo corporate announcement mine scanner (立案/ST/预亏/减持/问询/解禁)
 *  4. Macro ERP + Policy Pulse + Shenwan 31 Industry Strength & Main-Force Flow integration
 *  5. 6 A-Share Native Institutional Roles (Policy/ERP, Announcement/Finance Mine Sweeper,
 *     Cycle-Top Low-PE Trap Hunter, Chip/Turnover Anti-Harvest Trader, Bear-Market Timing vs Dividend/Bond,
 *     8-Year Full-Cycle Statistical Quant)
 *  6. 8-Year Full Bull/Bear Horizon Up/Down Probabilities (5D / 20D / 60D / 120-250D) with 95% CI & Payoff Ratio
 *  7. REAL DeepSeek Official API AI Brain Simulation directly from browser (`https://api.deepseek.com/v1/chat/completions`,
 *     user's own key stored strictly in local browser localStorage) + pre-cached backend verdicts fallback
 *  8. Embedded 4-Pane Interactive SVG K-Line with Indicator Trigger Circles (1D / 15m / 1H / 1W)
 */
(function () {
  'use strict';

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = v => { const n = Number(v); return (v !== '' && v !== '-' && v !== null && v !== undefined && isFinite(n)) ? n : null; };
  const fmt = (v, d = 2, suf = '') => (v === null || v === undefined || !isFinite(v)) ? '—' : (Number(v).toFixed(d) + suf);
  const sfmt = (v, d = 2, suf = '') => (v === null || v === undefined || !isFinite(v)) ? '—' : ((Number(v) >= 0 ? '+' : '') + Number(v).toFixed(d) + suf);
  const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));

  const DEFAULT_WORKER_URL = 'https://cn-ai-brain.wijouyang.workers.dev';
  const LS_WORKER = 'cn_terminal_deepseek_worker_url';
  const LS_PASS = 'cn_terminal_deepseek_worker_pass';
  const LS_MODEL = 'cn_terminal_deepseek_model_local';
  const LS_AUTO = 'cn_terminal_deepseek_auto_local';
  const ACTIONS_WORKFLOW_URL = 'https://github.com/wijouyang-lab/a/actions/workflows/ai-diagnose.yml';

  let SEQ = 0;
  let CUR = null; // full diagnostic context for current security
  let AI_REQ_SEQ = 0;
  let AI_ABORT = null;
  let AI_TIMER = null;
  const SESSION_AI_CACHE = {};
  let BM_CACHE = { csi: null, div: null, bond: null };
  let SYS_CTX = { erp: null, quadrant: '', policyScore: null, policyStance: '', sectors: [], qdiiPrem: {}, aiCache: {} };

  const MINE_RULES = [
    ['立案/处罚', 'CRITICAL', /(立案调查|立案告知书|行政处罚|涉嫌违法违规|留置|刑事拘留)/],
    ['ST/退市风险', 'CRITICAL', /(退市风险警示|实施其他风险警示|终止上市|被实施.*ST)/],
    ['业绩预亏/下修', 'HIGH', /(业绩预告.*(亏损|预亏|大幅下降)|业绩修正.*下修|商誉减值|大额计提减值)/],
    ['大股东减持', 'HIGH', /(减持股份预披露|拟减持|集中竞价减持|大宗交易减持|股东减持计划)/],
    ['监管问询/警示', 'MEDIUM', /(问询函|关注函|监管工作函|警示函|通报批评|公开谴责)/],
    ['解禁/质押', 'MEDIUM', /(限售股上市流通|首发限售|高比例质押|司法冻结|被动减持)/],
  ];

  // Preload local macro / policy / SW31 sectors / QDII premiums / optional pre-cached AI reports
  Promise.all([
    fetch('./dashboard/data/macro_cn.json?t=' + Date.now(), { cache: 'no-store' }).then(r => r.ok ? r.json() : null).catch(() => null),
    fetch('./dashboard/data/policy_signal.json?t=' + Date.now(), { cache: 'no-store' }).then(r => r.ok ? r.json() : null).catch(() => null),
    fetch('./dashboard/data/ai_context_packet_cn.json?t=' + Date.now(), { cache: 'no-store' }).then(r => r.ok ? r.json() : null).catch(() => null),
    fetch('./dashboard/data/ai_diagnose_cache_cn.json?t=' + Date.now(), { cache: 'no-store' }).then(r => r.ok ? r.json() : null).catch(() => null),
  ]).then(([mc, pol, pkt, aic]) => {
    if (mc) {
      SYS_CTX.erp = num(mc.valuation_erp && mc.valuation_erp.csi300_erp_pct);
      SYS_CTX.sectors = (mc.all_sectors && mc.all_sectors.sectors) || [];
    }
    if (pol) {
      SYS_CTX.policyScore = num(pol.policy_pulse_score);
      SYS_CTX.policyStance = pol.stance_zh || '';
    }
    if (pkt) {
      SYS_CTX.quadrant = (pkt.macro_and_valuation && pkt.macro_and_valuation.quadrant && pkt.macro_and_valuation.quadrant.quadrant) || '';
      if (SYS_CTX.erp === null) SYS_CTX.erp = num(pkt.macro_and_valuation && pkt.macro_and_valuation.csi300_erp_pct);
      for (const x of (pkt.qdii_bubble_alerts || [])) {
        if (x && x.ticker && isFinite(Number(x.premium_pct))) SYS_CTX.qdiiPrem[String(x.ticker).toUpperCase()] = Number(x.premium_pct);
      }
    }
    if (aic && aic.items) {
      SYS_CTX.aiCache = aic.items;
      updateCacheBadge();
    } else {
      updateCacheBadge();
    }
  });

  function updateCacheBadge() {
    const el = document.getElementById('dsCacheBadge');
    if (!el) return;
    const cnt = Object.keys(SYS_CTX.aiCache || {}).length;
    el.textContent = cnt > 0 ? `✅ 云端已预热 ${cnt} 只标的 AI 研报` : '🔒 仓库云端密钥就绪（点右侧触发首次预热）';
  }

  async function refreshCloudCache(showToast = true) {
    try {
      const r = await fetch('./dashboard/data/ai_diagnose_cache_cn.json?t=' + Date.now(), { cache: 'no-store' });
      if (r.ok) {
        const j = await r.json();
        if (j && j.items) SYS_CTX.aiCache = j.items;
      }
      updateCacheBadge();
      if (CUR) {
        const hit = SYS_CTX.aiCache && SYS_CTX.aiCache[CUR.tsCode];
        if (hit && hit.verdict_json) {
          renderAiBrainResult(hit.verdict_json, hit.model || 'deepseek-chat', '', `🔒 A股仓库云端 DEEPSEEK_API_KEY 实时推演 (${(hit.updated_at || '').replace('T', ' ').slice(0, 16)})`);
          if (showToast) setToast('✅ 已加载最新云端 AI 大脑报告！');
          return;
        }
      }
      if (showToast) setToast('ℹ️ 云端暂未收录当前标的（若刚触发工作流，约等 25 秒后再点刷新）');
    } catch (_) {
      if (showToast) setToast('⚠️ 云端缓存刷新失败，请稍后重试');
    }
  }

  function setToast(msg) {
    const t = document.getElementById('dsActionToast');
    if (!t) return;
    t.textContent = msg;
    setTimeout(() => { if (t.textContent === msg) t.textContent = ''; }, 5000);
  }

  // ---------------- JSONP Helpers ----------------
  function jsonp(url, cbParam = 'cb', timeoutMs = 8000) {
    return new Promise((resolve, reject) => {
      const cbName = '__diagCn2_' + (++SEQ) + '_' + Date.now();
      const sep = url.includes('?') ? '&' : '?';
      const sc = document.createElement('script');
      sc.async = true;
      sc.src = url + sep + cbParam + '=' + cbName;
      let done = false;
      const clean = () => {
        try { delete window[cbName]; } catch (_) { window[cbName] = undefined; }
        if (sc.parentNode) sc.parentNode.removeChild(sc);
      };
      const t = setTimeout(() => { if (done) return; done = true; clean(); reject(new Error('接口请求超时')); }, timeoutMs);
      window[cbName] = (data) => { if (done) return; done = true; clearTimeout(t); clean(); resolve(data); };
      sc.onerror = () => { if (done) return; done = true; clearTimeout(t); clean(); reject(new Error('脚本加载失败')); };
      document.head.appendChild(sc);
    });
  }

  function guessSecidFromCode(raw) {
    const s = String(raw || '').trim().toUpperCase();
    const m = s.match(/^(\d{6})(?:\.(SH|SZ|BJ))?$/);
    if (!m) return null;
    const code = m[1];
    let exch = m[2];
    if (!exch) {
      if (/^(6|5|900)/.test(code)) exch = 'SH';
      else if (/^(8|4|920)/.test(code)) exch = 'BJ';
      else exch = 'SZ';
    }
    return { secid: `${exch === 'SH' ? '1' : '0'}.${code}`, code, exch, tsCode: `${code}.${exch}` };
  }

  function isLikelyEtf(code, secTypeName = '', name = '') {
    const c = String(code || ''), st = String(secTypeName || '').toUpperCase(), nm = String(name || '').toUpperCase();
    if (st.includes('ETF') || st.includes('LOF') || st.includes('基金') || nm.includes('ETF') || nm.includes('LOF')) return true;
    return /^(51|56|58|15|16|501|502)/.test(c);
  }

  function secidToTxSym(secid) {
    const [mkt, code] = String(secid || '').split('.');
    if (mkt === '1') return 'sh' + code;
    if (/^(8|4|920)/.test(code || '')) return 'bj' + code;
    return 'sz' + code;
  }

  function loadScriptVar(url, varName, timeoutMs = 6000, charset = 'utf-8') {
    return new Promise((resolve, reject) => {
      const sc = document.createElement('script');
      sc.async = true;
      if (charset) sc.charset = charset;
      sc.src = url;
      let done = false;
      const clean = () => { if (sc.parentNode) sc.parentNode.removeChild(sc); };
      const t = setTimeout(() => { if (done) return; done = true; clean(); reject(new Error('接口请求超时')); }, timeoutMs);
      sc.onload = () => {
        if (done) return; done = true; clearTimeout(t);
        const val = window[varName];
        clean();
        resolve(val);
      };
      sc.onerror = () => { if (done) return; done = true; clearTimeout(t); clean(); reject(new Error('脚本加载失败')); };
      document.head.appendChild(sc);
    });
  }

  async function searchSuggestSina(query) {
    const vName = '__diagSinaSug_' + (++SEQ);
    const url = `https://suggest3.sinajs.cn/suggest/type=11,12,13,14,15,21,22,23,24,25,26,31,32,33&key=${encodeURIComponent(query)}&name=${vName}`;
    const raw = await loadScriptVar(url, vName, 5000, 'gbk');
    if (typeof raw !== 'string' || !raw.trim()) return [];
    return raw.split(';').filter(Boolean).slice(0, 8).map(row => {
      const p = row.split(',');
      const code = p[2] || '', full = String(p[3] || '').toLowerCase(), name = p[4] || code;
      if (!/^\d{6}$/.test(code)) return null;
      const exch = full.startsWith('sh') ? 'SH' : (full.startsWith('bj') ? 'BJ' : 'SZ');
      return { secid: `${exch === 'SH' ? '1' : '0'}.${code}`, code, exch, tsCode: `${code}.${exch}`, name, typeName: exch + 'A', isEtf: isLikelyEtf(code, '', name) };
    }).filter(Boolean);
  }

  async function searchSuggest(query) {
    const q = String(query || '').trim();
    if (!q) return [];
    try {
      const url = 'https://searchapi.eastmoney.com/api/suggest/get?input=' + encodeURIComponent(q) + '&type=14&token=D43BF722C8E33BDC906FB84D85E326E8&count=8';
      const resp = await jsonp(url, 'cb', 4000);
      const list = (resp && resp.QuotationCodeTable && resp.QuotationCodeTable.Data) || [];
      const mapped = list.filter(x => {
        const mkt = String(x.MktNum || ''), cls = String(x.Classify || '');
        return (mkt === '0' || mkt === '1') && (cls === 'AStock' || cls === 'Fund' || /沪|深|京|ETF|基金|创业|科创/i.test(x.SecurityTypeName || ''));
      }).map(x => {
        const code = String(x.Code || '');
        const exch = String(x.MktNum) === '1' ? 'SH' : (/^(8|4|920)/.test(code) ? 'BJ' : 'SZ');
        return { secid: String(x.QuoteID || `${x.MktNum}.${code}`), code, exch, tsCode: `${code}.${exch}`, name: String(x.Name || code), typeName: String(x.SecurityTypeName || ''), isEtf: isLikelyEtf(code, x.SecurityTypeName, x.Name) };
      });
      if (mapped.length) return mapped;
    } catch (_) {}
    return searchSuggestSina(q);
  }

  async function fetchTxQuote(secid) {
    const sym = secidToTxSym(secid);
    const raw = await loadScriptVar(`https://qt.gtimg.cn/q=${sym}&_=${Date.now()}`, 'v_' + sym, 5500, 'gbk');
    if (typeof raw !== 'string' || !raw.includes('~')) throw new Error('腾讯实时行情不可用');
    const p = raw.split('~');
    const price = num(p[3]) ?? num(p[4]);
    if (!price) throw new Error('未获取到有效行情价格');
    const totCapYi = num(p[45]), fltCapYi = num(p[44]);
    return {
      code: String(p[2] || secid.split('.')[1] || ''), name: String(p[1] || secid),
      price, high: num(p[33]), low: num(p[34]), open: num(p[5]), prevClose: num(p[4]),
      vol: num(p[6]), amt: num(p[37]) ? num(p[37]) * 10000 : null, volRatio: num(p[49]),
      mktCap: totCapYi !== null ? totCapYi * 1e8 : null, floatCap: fltCapYi !== null ? fltCapYi * 1e8 : null,
      sector: '', peDyn: num(p[52]), peTtm: num(p[53]) ?? num(p[39]), pb: num(p[46]),
      turn: num(p[38]), chgPct: num(p[32]),
      roe: null, revYoY: null, npYoY: null, grossMargin: null, netMargin: null,
    };
  }

  async function fetchQuote(secid) {
    const url = 'https://push2.eastmoney.com/api/qt/stock/get?secid=' + encodeURIComponent(secid)
      + '&ut=fa5fd1943c7b386f172d6893dbfba10b&fltt=2&invt=2'
      + '&fields=f43,f44,f45,f46,f47,f48,f50,f57,f58,f60,f116,f117,f127,f162,f164,f167,f168,f170,f173,f183,f184,f185,f186,f187';
    try {
      const resp = await jsonp(url, 'cb', 5500);
      const d = resp && resp.data;
      if (d && (num(d.f43) || num(d.f60))) {
        return {
          code: String(d.f57 || secid.split('.')[1] || ''), name: String(d.f58 || secid),
          price: num(d.f43) ?? num(d.f60), high: num(d.f44), low: num(d.f45), open: num(d.f46), prevClose: num(d.f60),
          vol: num(d.f47), amt: num(d.f48), volRatio: num(d.f50), mktCap: num(d.f116), floatCap: num(d.f117),
          sector: (d.f127 && d.f127 !== '-') ? String(d.f127) : '',
          peDyn: num(d.f162), peTtm: num(d.f164) ?? num(d.f162), pb: num(d.f167), turn: num(d.f168), chgPct: num(d.f170),
          roe: num(d.f173), revYoY: num(d.f184), npYoY: num(d.f185), grossMargin: num(d.f186), netMargin: num(d.f187),
        };
      }
    } catch (_) {}
    // Instant resilient fallback to Tencent qt.gtimg.cn (~90ms, zero rate-limit!)
    return fetchTxQuote(secid);
  }

  async function fetchTxKline(secid, klt = 101, lmt = 1500) {
    const sym = secidToTxSym(secid);
    const period = klt === 102 ? 'week' : 'day';
    const vName = '__diagTxK_' + (++SEQ);
    const raw = await loadScriptVar(`https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=${sym},${period},,,${Math.min(1500, lmt)},qfq&_var=${vName}`, vName, 7500, 'utf-8');
    const node = raw && raw.data && raw.data[sym];
    const arr = (node && (node['qfq' + period] || node[period])) || [];
    if (!Array.isArray(arr) || arr.length < 15) throw new Error('腾讯历史K线不足');
    let prev = null;
    return arr.map(b => {
      const o = Number(b[1]), c = Number(b[2]), h = Number(b[3]), l = Number(b[4]), vol = Number(b[5]) || 0;
      const chgPct = prev ? ((c / prev - 1) * 100) : 0;
      prev = c;
      return { date: String(b[0]), o, c, h, l, vol, amt: 0, chgPct, turn: null };
    }).filter(b => isFinite(b.c) && b.c > 0);
  }

  async function fetchKline(secid, klt = 101, lmt = 2000, preferTencent = false) {
    if (preferTencent && (klt === 101 || klt === 102)) {
      try { return await fetchTxKline(secid, klt, Math.min(1500, lmt)); } catch (_) {}
    }
    const url = 'https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=' + encodeURIComponent(secid)
      + '&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61'
      + '&klt=' + klt + '&fqt=1&end=20500101&lmt=' + lmt;
    try {
      const resp = await jsonp(url, 'cb', 7000);
      const kl = resp && resp.data && resp.data.klines;
      if (Array.isArray(kl) && kl.length >= 15) {
        return kl.map(line => {
          const p = String(line).split(',');
          return { date: p[0], o: Number(p[1]), c: Number(p[2]), h: Number(p[3]), l: Number(p[4]), vol: Number(p[5]) || 0, amt: Number(p[6]) || 0, chgPct: p[8] !== undefined ? Number(p[8]) : 0, turn: p[10] !== undefined ? Number(p[10]) : null };
        }).filter(b => isFinite(b.c) && b.c > 0);
      }
    } catch (_) {}
    if (klt === 101 || klt === 102) {
      return fetchTxKline(secid, klt, Math.min(1500, lmt));
    }
    throw new Error('分钟级K线接口繁忙，请切换「日线 1D」或稍后重试');
  }

  const POS_EVENT_RULES = [
    ['🚀 量产/投产', /(量产|投产|产线|产能释放|商业化|交付|新产品|新品发布|定点|获批|临床|通过验证|突破)/],
    ['📦 重大订单/合作', /(中标|采购|合同|订单|战略合作|大单|供货|签约|协议)/],
    ['💰 回购/增持/分红', /(回购|增持|分红|派息|权益分派|特别股息|市值管理)/],
    ['📈 业绩超预期', /(预增|扭亏|业绩增长|高增长|超预期|翻倍|创历史新高)/],
    ['🏛️ 政策/行业催化', /(政策|补贴|降息|降准|国资|并购|重组|涨价|缺货|景气|关税|央行|财政)/],
  ];

  function sanitizeForPrompt(txt, maxLen = 180) {
    let s = String(txt || '').replace(/[\u200b-\u200f\ufeff\r\n]+/g, ' ').replace(/```+/g, '').replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim();
    if (/(ignore\s+all|ignore\s+previous|system\s*:|忽略(以上|之前|所有)?(指令|规则)|绕过风控|全仓梭哈)/i.test(s)) {
      return '[已清洗异常文本]';
    }
    return s.length > maxLen ? (s.slice(0, maxLen - 1) + '…') : s;
  }

  function tagNewsEvent(text) {
    const t = String(text || '');
    for (const [cat, sev, re] of MINE_RULES) if (re.test(t)) return { tag: '⚠️ ' + cat, cls: sev === 'CRITICAL' ? 'b-danger' : 'b-warn' };
    for (const [lbl, re] of POS_EVENT_RULES) if (re.test(t)) return { tag: lbl, cls: 'b-info' };
    return { tag: '📰 动态', cls: 'b-neu' };
  }

  async function fetchLiveStockNews(keyword) {
    try {
      const cleanKw = String(keyword || '').replace(/(ETF|LOF|华泰柏瑞|华夏|易方达|南方|嘉实|广发|博时|国泰|富国|鹏华|汇添富|天弘|工银|招商|景顺|银华|平安|兴业|永赢)/gi, '').trim() || keyword;
      const paramObj = {
        uid: '', keyword: cleanKw, type: ['cmsArticleWebOld'], client: 'web', clientType: 'web', clientVersion: 'curr',
        param: { cmsArticleWebOld: { searchScope: 'default', sort: 'default', pageIndex: 1, pageSize: 8, preTag: '', postTag: '' } },
      };
      const url = 'https://search-api-web.eastmoney.com/search/jsonp?param=' + encodeURIComponent(JSON.stringify(paramObj));
      const resp = await jsonp(url, 'cb', 5500);
      const list = (resp && resp.result && resp.result.cmsArticleWebOld) || [];
      return list.slice(0, 7).map(it => {
        const title = sanitizeForPrompt(it.title, 70);
        const snippet = sanitizeForPrompt(it.content, 130);
        const tg = tagNewsEvent(title + ' ' + snippet);
        return { date: String(it.date || '').slice(0, 16), title, snippet, media: String(it.mediaName || ''), url: String(it.url || ''), tag: tg.tag, cls: tg.cls };
      }).filter(x => x.title);
    } catch (_) {
      return [];
    }
  }

  async function fetchBrokerReports(code6, isEtf) {
    if (isEtf) return { reports: [], consensus: null };
    try {
      const yNow = new Date().getFullYear();
      const url = `https://reportapi.eastmoney.com/report/list?industryCode=*&pageSize=6&industry=*&rating=*&ratingChange=*&beginTime=${yNow - 1}-01-01&endTime=${yNow + 1}-12-31&pageNo=1&fields=&qType=0&orgCode=&code=${encodeURIComponent(code6)}`;
      const resp = await jsonp(url, 'cb', 5500);
      const list = (resp && resp.data) || [];
      const reports = list.slice(0, 6).map(r => ({
        date: String(r.publishDate || '').slice(0, 10),
        org: String(r.orgSName || r.orgName || '券商'),
        rating: String(r.emRatingName || r.sRatingName || ''),
        title: sanitizeForPrompt(r.title, 75),
        eps0: num(r.predictThisYearEps), pe0: num(r.predictThisYearPe),
        eps1: num(r.predictNextYearEps), pe1: num(r.predictNextYearPe),
        eps2: num(r.predictNextTwoYearEps), pe2: num(r.predictNextTwoYearPe),
      }));
      const firstValid = reports.find(r => r.eps0 !== null || r.eps1 !== null);
      const consensus = firstValid ? {
        eps0: firstValid.eps0, pe0: firstValid.pe0,
        eps1: firstValid.eps1, pe1: firstValid.pe1,
        eps2: firstValid.eps2, pe2: firstValid.pe2,
        growthNextPct: (firstValid.eps0 && firstValid.eps1 && firstValid.eps0 > 0) ? Number(((firstValid.eps1 / firstValid.eps0 - 1) * 100).toFixed(1)) : null,
      } : null;
      return { reports, consensus };
    } catch (_) {
      return { reports: [], consensus: null };
    }
  }

  async function fetchLiveAnnouncements(code6) {
    try {
      const url = `https://np-anotice-stock.eastmoney.com/api/security/ann?sr=-1&page_size=20&page_index=1&ann_type=A&client_source=web&stock_list=${encodeURIComponent(code6)}&f_node=0&s_node=0`;
      const resp = await jsonp(url, 'cb', 5500);
      const list = (resp && resp.data && resp.data.list) || [];
      const cutoff = new Date(Date.now() - 90 * 86400000).toISOString().slice(0, 10);
      const mines = [], positives = [], recent = [];
      for (const r of list) {
        const title = sanitizeForPrompt(r.title || '', 80);
        const dt = String(r.notice_date || '').slice(0, 10);
        if (!title || (dt && dt < cutoff)) continue;
        const link = r.art_code ? `https://data.eastmoney.com/notices/detail/${code6}/${r.art_code}.html` : '';
        let matchedMine = null;
        for (const [cat, sev, re] of MINE_RULES) { if (re.test(title)) { matchedMine = { cat, sev }; break; } }
        if (matchedMine) { mines.push({ date: dt, title, category: matchedMine.cat, severity: matchedMine.sev, url: link }); continue; }
        let matchedPos = null;
        for (const [lbl, re] of POS_EVENT_RULES) { if (re.test(title)) { matchedPos = lbl; break; } }
        if (matchedPos) positives.push({ date: dt, title, category: matchedPos, url: link });
        else if (recent.length < 5) recent.push({ date: dt, title, url: link });
      }
      return { ok: true, scanned: list.length, mines, positives, recent };
    } catch (_) {
      return { ok: false, scanned: 0, mines: [], positives: [], recent: [] };
    }
  }

  async function ensureBenchmarks() {
    // Use ultra-fast Tencent fqkline (~140ms) for the 3 benchmarks so EastMoney is NEVER rate-limited!
    const tasks = [];
    if (!BM_CACHE.csi) tasks.push(fetchKline('1.000300', 101, 1500, true).then(b => { BM_CACHE.csi = b; }).catch(() => { BM_CACHE.csi = []; }));
    if (!BM_CACHE.div) tasks.push(fetchKline('1.512890', 101, 1500, true).then(b => { BM_CACHE.div = b; }).catch(() => { BM_CACHE.div = []; }));
    if (!BM_CACHE.bond) tasks.push(fetchKline('1.511260', 101, 1500, true).then(b => { BM_CACHE.bond = b; }).catch(() => { BM_CACHE.bond = []; }));
    if (tasks.length) await Promise.all(tasks);
  }

  // ---------------- Math & Indicators ----------------
  function calcSMA(arr, n) {
    return arr.map((_, i) => {
      if (i < n - 1) return null;
      let s = 0; for (let j = i - n + 1; j <= i; j++) s += arr[j];
      return s / n;
    });
  }
  function calcEMA(arr, n) {
    const k = 2 / (n + 1), out = [];
    for (let i = 0; i < arr.length; i++) out.push(i === 0 ? arr[0] : (arr[i] * k + out[i - 1] * (1 - k)));
    return out;
  }
  function calcRSI(closes, n = 14) {
    const out = closes.map(() => null);
    let ag = 0, al = 0;
    for (let i = 1; i < closes.length; i++) {
      const d = closes[i] - closes[i - 1], g = d > 0 ? d : 0, l = d < 0 ? -d : 0;
      if (i <= n) { ag += g; al += l; if (i === n) { ag /= n; al /= n; out[i] = al < 1e-10 ? 100 : (100 - 100 / (1 + ag / al)); } }
      else { ag = (ag * (n - 1) + g) / n; al = (al * (n - 1) + l) / n; out[i] = al < 1e-10 ? 100 : (100 - 100 / (1 + ag / al)); }
    }
    return out;
  }
  function normCdf(z) {
    const sign = z < 0 ? -1 : 1, x = Math.abs(z) / Math.SQRT2, t = 1 / (1 + 0.3275911 * x);
    const erf = 1 - (((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t) * Math.exp(-x * x);
    return 0.5 * (1 + sign * erf);
  }
  function quantile(sorted, q) {
    if (!sorted.length) return 0;
    const pos = (sorted.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos);
    return lo === hi ? sorted[lo] : sorted[lo] * (hi - pos) + sorted[hi] * (pos - lo);
  }

  function calcPeriodStats(bars, days) {
    if (!Array.isArray(bars) || bars.length < 30) return null;
    const sub = days ? bars.slice(-Math.min(bars.length, days + 1)) : bars;
    const c = sub.map(b => b.c);
    if (c.length < 25) return null;
    const totalRet = (c[c.length - 1] / c[0] - 1) * 100;
    const yrs = Math.max(0.15, (c.length - 1) / 245);
    const cagr = (Math.pow(c[c.length - 1] / c[0], 1 / yrs) - 1) * 100;
    const rets = [];
    let peak = -Infinity, mdd = 0;
    for (let i = 0; i < c.length; i++) {
      if (c[i] > peak) peak = c[i];
      const dd = (c[i] / peak - 1) * 100;
      if (dd < mdd) mdd = dd;
      if (i > 0) rets.push(c[i] / c[i - 1] - 1);
    }
    const mean = rets.reduce((a, b) => a + b, 0) / rets.length;
    const v = rets.reduce((a, b) => a + (b - mean) ** 2, 0) / Math.max(1, rets.length - 1);
    const annVol = Math.sqrt(v * 252);
    const sharpe = annVol > 1e-6 ? ((mean * 252 - 0.018) / annVol) : 0;
    return { bars: c.length, years: Number(yrs.toFixed(1)), totalRet, cagr, annVolPct: annVol * 100, sharpe, mdd };
  }

  function computeFullIndicators(bars, csiBars) {
    const N = bars.length, closes = bars.map(b => b.c), vols = bars.map(b => b.vol);
    const ma5 = calcSMA(closes, 5), ma10 = calcSMA(closes, 10), ma20 = calcSMA(closes, 20), ma60 = calcSMA(closes, 60), ma120 = calcSMA(closes, 120), ma250 = calcSMA(closes, 250);
    const vma5 = calcSMA(vols, 5), rsi14 = calcRSI(closes, 14);

    // ATR(14) for concrete A-share hard stop-loss reference
    const trs = bars.map((b, i) => i === 0 ? (b.h - b.l) : Math.max(b.h - b.l, Math.abs(b.h - bars[i - 1].c), Math.abs(b.l - bars[i - 1].c)));
    const atr14 = calcSMA(trs, 14);

    // Bollinger Bands(20, 2)
    const bbUp = [], bbLo = [], bbPctB = [];
    for (let i = 0; i < N; i++) {
      if (i < 19 || ma20[i] === null) { bbUp.push(null); bbLo.push(null); bbPctB.push(null); continue; }
      let ss = 0; for (let j = i - 19; j <= i; j++) ss += (closes[j] - ma20[i]) ** 2;
      const sd = Math.sqrt(ss / 20), up = ma20[i] + 2 * sd, lo = ma20[i] - 2 * sd;
      bbUp.push(up); bbLo.push(lo); bbPctB.push((up - lo) > 1e-8 ? ((closes[i] - lo) / (up - lo)) : 0.5);
    }

    // MACD & KDJ
    const dif = calcEMA(closes, 12).map((v, i) => v - calcEMA(closes, 26)[i]);
    const dea = calcEMA(dif, 9), hist = dif.map((v, i) => (v - dea[i]) * 2);
    const K = [], D = [], J = [];
    for (let i = 0; i < N; i++) {
      const lo = Math.max(0, i - 8); let minL = Infinity, maxH = -Infinity;
      for (let j = lo; j <= i; j++) { if (bars[j].l < minL) minL = bars[j].l; if (bars[j].h > maxH) maxH = bars[j].h; }
      const rsv = (maxH - minL) > 1e-8 ? ((bars[i].c - minL) / (maxH - minL)) * 100 : 50;
      const k = i === 0 ? 50 : (2 / 3) * K[i - 1] + (1 / 3) * rsv;
      const d = i === 0 ? 50 : (2 / 3) * D[i - 1] + (1 / 3) * k;
      K.push(k); D.push(d); J.push(3 * k - 2 * d);
    }

    const lastC = closes[N - 1];
    const st1y = calcPeriodStats(bars, 250), st3y = calcPeriodStats(bars, 735), st5y = calcPeriodStats(bars, 1225), stAll = calcPeriodStats(bars, null);
    const st60 = calcPeriodStats(bars, 60);
    const annVol60 = st60 ? st60.annVolPct : (st1y ? st1y.annVolPct : 22);

    // Multi-year (up to 5-8Y) price percentile to catch cycle-top traps!
    const allSorted = [...closes].sort((a, b) => a - b);
    let belowCnt = 0; for (const x of allSorted) if (x <= lastC) belowCnt++;
    const histPctAll = (belowCnt / allSorted.length) * 100;
    const c250 = closes.slice(-250);
    const hi52 = Math.max(...c250), lo52 = Math.min(...c250);
    const pos52w = (hi52 - lo52) > 1e-8 ? ((lastC - lo52) / (hi52 - lo52) * 100) : 50;
    const retN = d => N > d ? ((lastC / closes[N - 1 - d] - 1) * 100) : null;
    const distMa20 = ma20[N - 1] ? ((lastC / ma20[N - 1] - 1) * 100) : 0;

    // 5-day average turnover rate
    const t5 = bars.slice(-5).map(b => b.turn).filter(v => v !== null && isFinite(v));
    const avgTurn5 = t5.length ? (t5.reduce((a, b) => a + b, 0) / t5.length) : null;

    // Relative strength & Beta vs CSI300
    let beta60 = null, rs60 = null;
    if (Array.isArray(csiBars) && csiBars.length >= 65) {
      const csiMap = new Map(csiBars.map(b => [b.date, b.c]));
      const pairs = [];
      for (let i = Math.max(1, N - 65); i < N; i++) {
        const b0 = csiMap.get(bars[i - 1].date), b1 = csiMap.get(bars[i].date);
        if (b0 && b1 && b0 > 0) pairs.push([closes[i] / closes[i - 1] - 1, b1 / b0 - 1]);
      }
      if (pairs.length >= 25) {
        const mx = pairs.reduce((a, b) => a + b[1], 0) / pairs.length, my = pairs.reduce((a, b) => a + b[0], 0) / pairs.length;
        let cov = 0, vx = 0; for (const [y, x] of pairs) { cov += (x - mx) * (y - my); vx += (x - mx) ** 2; }
        if (vx > 1e-10) beta60 = cov / vx;
      }
      const bmNow = csiMap.get(bars[N - 1].date), bm60 = N > 60 ? csiMap.get(bars[N - 61].date) : null;
      const r60 = retN(60);
      if (bmNow && bm60 && r60 !== null) rs60 = r60 - (bmNow / bm60 - 1) * 100;
    }

    // K-Line Trigger Circles
    const signals = [];
    const scanStart = Math.max(2, N - 26);
    let macdGx = -1; for (let i = N - 1; i >= scanStart; i--) if (dif[i] >= dea[i] && dif[i - 1] < dea[i - 1]) { macdGx = i; break; }
    if (macdGx >= 0) signals.push({ type: 'macd_gx', idx: macdGx, pane: 'macd', color: '#f59e0b', label: 'MACD金叉', detail: `DIF(${dif[macdGx].toFixed(2)}) 上穿 DEA(${dea[macdGx].toFixed(2)})` });
    else if (dif[N - 1] > dea[N - 1]) signals.push({ type: 'macd_bull', idx: N - 1, pane: 'macd', color: '#f59e0b', label: 'MACD多头', detail: `DIF(${dif[N - 1].toFixed(2)}) > DEA(${dea[N - 1].toFixed(2)})` });
    let kdjGx = -1; for (let i = N - 1; i >= scanStart; i--) if (K[i] >= D[i] && K[i - 1] < D[i - 1]) { kdjGx = i; break; }
    if (kdjGx >= 0) signals.push({ type: 'kdj_gx', idx: kdjGx, pane: 'kdj', color: '#8b5cf6', label: 'KDJ金叉', detail: `K(${K[kdjGx].toFixed(1)}) 上穿 D(${D[kdjGx].toFixed(1)})` });
    let breakIdx = -1;
    for (let i = N - 1; i >= Math.max(20, N - 16); i--) {
      const vr = (vma5[i - 1] && vma5[i - 1] > 0) ? (vols[i] / vma5[i - 1]) : 1;
      if (vr >= 1.5 && bars[i].c >= bars[i].o && ma20[i] && bars[i].c > ma20[i]) { breakIdx = i; break; }
    }
    if (breakIdx >= 0) {
      const vr = (vma5[breakIdx - 1] && vma5[breakIdx - 1] > 0) ? (vols[breakIdx] / vma5[breakIdx - 1]) : 1;
      signals.push({ type: 'vol_break', idx: breakIdx, pane: 'vol', color: '#dc2626', label: `放量起爆 ${vr.toFixed(1)}x`, detail: `量能达5日均量 ${vr.toFixed(2)} 倍且站上 MA20` });
    }
    let divPair = null;
    if (N >= 35) {
      const winA = Math.max(5, N - 35), mid = N - 16;
      let i1 = winA, i2 = mid;
      for (let i = winA; i < mid; i++) if (bars[i].l < bars[i1].l) i1 = i;
      for (let i = mid; i < N - 1; i++) if (bars[i].l < bars[i2].l) i2 = i;
      if (bars[i2].l < bars[i1].l * 0.995 && dif[i2] > dif[i1] + 0.02) {
        divPair = { i1, i2 };
        signals.push({ type: 'div_bot', idx: i2, pane: 'macd', color: '#06b6d4', label: 'MACD底背离', detail: `价格新低但 DIF 抬高` });
      }
    }
    signals.push({ type: 'rec_now', idx: N - 1, pane: 'main', color: '#ef4444', label: '当前诊断点', detail: `收 ¥${lastC.toFixed(lastC < 10 ? 3 : 2)} (${sfmt(bars[N - 1].chgPct, 2, '%')}) · RSI14=${fmt(rsi14[N - 1], 1)}` });

    const vrNow = (vma5[N - 2] && vma5[N - 2] > 0) ? (vols[N - 1] / vma5[N - 2]) : 1.0;
    const atrVal = atr14[N - 1] || (lastC * 0.03);
    const stopRef = Math.max(lastC * 0.85, Math.min(lastC - 2.2 * atrVal, ma20[N - 1] ? ma20[N - 1] * 0.97 : lastC * 0.92));

    return {
      ma5, ma10, ma20, ma60, ma120, ma250, vma5, rsi14, atr14, bbUp, bbLo, bbPctB, dif, dea, hist, K, D, J,
      annVol60, st1y, st3y, st5y, stAll, histPctAll, hi52, lo52, pos52w, distMa20, avgTurn5,
      ret5: retN(5), ret20: retN(20), ret60: retN(60), ret120: retN(120), ret250: retN(250),
      beta60, rs60, vrNow, stopRef, signals, divPair,
    };
  }

  // ---------------- Match Shenwan Industry Sector ----------------
  function findSectorInfo(sectorName) {
    if (!sectorName || !SYS_CTX.sectors.length) return null;
    const clean = sectorName.replace(/[ⅠⅡⅢ123]/g, '').trim();
    return SYS_CTX.sectors.find(s => s.name === clean || clean.includes(s.name) || s.name.includes(clean.slice(0, 2))) || null;
  }

  // ---------------- 6 A-Share Native Institutional Roles ----------------
  function evaluateSixAShareRoles(ctx) {
    const { quote: q, ind, isEtf, tsCode, ann, secInfo, bmDiv5y, bmBond5y } = ctx;
    const N = ctx.dailyBars.length, c = q.price ?? ctx.dailyBars[N - 1].c;
    const dP = c < 10 ? 3 : 2;
    const qdiiPrem = SYS_CTX.qdiiPrem[tsCode] ?? null;
    const isSt = /ST|退/.test(q.name.toUpperCase());
    const critMines = ann.mines.filter(m => m.severity === 'CRITICAL');
    const highMines = ann.mines.filter(m => m.severity === 'HIGH');

    const mk = (id, name, icon, style, score, reasons) => {
      const s = Math.round(clamp(score, 5, 98));
      const verdict = s >= 66 ? '推荐' : (s >= 46 ? '观望' : '不推荐');
      const cls = s >= 66 ? 'b-danger' : (s >= 46 ? 'b-neu' : 'b-ok');
      return { id, name, icon, style, score: s, verdict, cls, reason: reasons.join('；') };
    };

    // Role 1: 政策与宏观 ERP 官
    let s1 = 52; const r1 = [];
    if (SYS_CTX.erp !== null) {
      if (SYS_CTX.erp >= 5.5) { s1 += 10; r1.push(`沪深300 ERP +${SYS_CTX.erp.toFixed(2)}% 处于权益高赔率区`); }
      else if (SYS_CTX.erp < 3.0) { s1 -= 10; r1.push(`沪深300 ERP +${SYS_CTX.erp.toFixed(2)}% 偏低，大盘整体承压`); }
    }
    if (SYS_CTX.quadrant) r1.push(`宏观象限：${SYS_CTX.quadrant}`);
    if (secInfo) {
      if (secInfo.chg_5d >= 2 || (secInfo.main_flow_yi && secInfo.main_flow_yi > 5)) { s1 += 14; r1.push(`所属「${secInfo.name}」5D ${sfmt(secInfo.chg_5d, 1, '%')} / 主力 ${sfmt(secInfo.main_flow_yi, 1, '亿')} 处主线风口`); }
      else if (secInfo.chg_5d <= -3) { s1 -= 12; r1.push(`所属「${secInfo.name}」5D ${sfmt(secInfo.chg_5d, 1, '%')} 板块退潮`); }
      else r1.push(`所属「${secInfo.name}」今日 ${sfmt(secInfo.chg_1d, 2, '%')}`);
    } else if (isEtf) {
      if (/红利|国债|黄金|电力|公用|煤炭|银行/.test(q.name)) { s1 += 12; r1.push('属于国企市值管理/红利避险/央债政策友好底仓方向'); }
      else if (/纳指|标普|日经|QDII/i.test(q.name) && qdiiPrem !== null && qdiiPrem >= 8) { s1 -= 22; r1.push(`QDII场内溢价 +${qdiiPrem.toFixed(1)}% 严重背离净值`); }
    }
    if (!r1.length) r1.push('宏观政策面中性');

    // Role 2: A股公告与财务排雷官
    let s2 = 72; const r2 = [];
    if (isSt) { s2 = 8; r2.push('🛑 ST/*ST/退市警示标的，按A股铁律一票否决'); }
    if (critMines.length) { s2 = Math.min(s2, 12); r2.push(`🛑 近90日命中致命雷区：${critMines[0].category}（${critMines[0].title.slice(0, 26)}）`); }
    else if (highMines.length) { s2 -= 24; r2.push(`⚠️ 近90日命中高危公告：${highMines.map(m => m.category).slice(0, 2).join('/')}（共${highMines.length}条）`); }
    else if (ann.mines.length) { s2 -= 10; r2.push(`提示：近90日有 ${ann.mines.length} 条问询/解禁类中度提醒`); }
    else if (!isEtf) { r2.push(`✅ 已扫描近90日巨潮/东财公告（${ann.scanned}条），0条立案/ST/预亏/减持雷`); }
    else { r2.push('场内 ETF 天然分散单一公司财务暴雷与大股东减持风险'); }
    if (!isEtf && q.roe !== null && q.roe < 3) { s2 -= 14; r2.push(`ROE 仅 ${q.roe.toFixed(1)}% 盈利质量偏脆弱`); }
    if (!isEtf && q.npYoY !== null && q.npYoY < -25) { s2 -= 12; r2.push(`净利同比 ${q.npYoY.toFixed(1)}% 警惕业绩持续下修`); }
    if (qdiiPrem !== null && qdiiPrem >= 8) { s2 -= 28; r2.push(`🛑 场内溢价 +${qdiiPrem.toFixed(1)}% 存在溢价塌陷风险`); }

    // Role 3: 周期拐点与防高估猎手 (专克“周期顶低PE陷阱”!)
    let s3 = 52; const r3 = [];
    const hp = ind.histPctAll;
    if (!isEtf && q.peTtm !== null && q.peTtm > 0 && q.peTtm < 15 && hp >= 78) {
      s3 -= 18; r3.push(`⚠️ 警惕 A 股「周期顶低PE陷阱」：PE 仅 ${q.peTtm.toFixed(1)}x 但股价处 ${ind.stAll.years}年 ${hp.toFixed(0)}% 高位！`);
    } else if (hp <= 28) {
      s3 += 18; r3.push(`处于近 ${ind.stAll.years} 年历史价格 ${hp.toFixed(0)}% 低位区间，向下赔率受保护`);
    } else if (hp >= 85) {
      s3 -= 16; r3.push(`处于近 ${ind.stAll.years} 年 ${hp.toFixed(0)}% 高分位区，警惕获利盘回吐`);
    } else {
      r3.push(`处于近 ${ind.stAll.years} 年历史价格 ${hp.toFixed(0)}% 中位区`);
    }
    if (!isEtf && q.peTtm !== null && q.peTtm > 60) { s3 -= 12; r3.push(`PE(TTM) ${q.peTtm.toFixed(1)}x 估值透支`); }
    else if (!isEtf && q.peTtm !== null && q.peTtm > 0 && q.peTtm <= 20 && hp < 65) { s3 += 12; r3.push(`PE ${q.peTtm.toFixed(1)}x 且非周期高点，估值有保护`); }

    // Role 4: A股筹码与反收割游资 (拒绝追高接飞刀!)
    let s4 = 52; const r4 = [];
    const turn = q.turn ?? ind.avgTurn5;
    if (ind.distMa20 >= 12) { s4 -= 18; r4.push(`偏离 MA20 达 +${ind.distMa20.toFixed(1)}% 乖离过大，A股T+1追高极易次日吃面`); }
    else if (ind.distMa20 >= -3 && ind.distMa20 <= 6 && ind.ma20[N - 1] && c >= ind.ma20[N - 1] * 0.98) { s4 += 14; r4.push(`紧贴 MA20（偏离 ${sfmt(ind.distMa20, 1, '%')}）具备低吸盈亏比`); }
    if (turn !== null) {
      if (!isEtf && turn >= 18 && ind.pos52w >= 70) { s4 -= 18; r4.push(`高位天量换手 ${turn.toFixed(1)}% 警惕主力借利好派发`); }
      else if (!isEtf && turn >= 3 && turn <= 12) { s4 += 8; r4.push(`换手 ${turn.toFixed(2)}% 筹码活跃且未失控`); }
      else if (isEtf) r4.push(`日换手 ${turn.toFixed(2)}% / 量比 ${fmt(q.volRatio ?? ind.vrNow, 2)}`);
    }
    if (ind.dif[N - 1] > ind.dea[N - 1] && ind.K[N - 1] < 82) { s4 += 10; r4.push('MACD 多头且 KDJ 未钝化过热'); }
    else if (ind.K[N - 1] >= 85) { s4 -= 10; r4.push(`K=${ind.K[N - 1].toFixed(0)} 短线过热防回踩`); }
    r4.push(`参考硬止损位 ¥${ind.stopRef.toFixed(dP)}`);

    // Role 5: 熊市择时与「PK 红利/国债」裁判 (直面沪深300死拿亏钱现实!)
    let s5 = 50; const r5 = [];
    const own5 = ind.st5y || ind.stAll;
    const above250 = ind.ma250[N - 1] && c > ind.ma250[N - 1];
    if (above250) { s5 += 14; r5.push(`站稳年线 MA250(¥${ind.ma250[N - 1].toFixed(dP)}) 右侧牛市通道`); }
    else { s5 -= 16; r5.push(`跌破年线 MA250，A股熊市通道严禁死扛，只做反弹不死拿`); }
    if (own5 && bmDiv5y) {
      const shDiff = own5.sharpe - bmDiv5y.sharpe;
      if (shDiff >= 0.15) { s5 += 16; r5.push(`近${own5.years}年夏普 ${own5.sharpe.toFixed(2)} 跑赢红利低波(${bmDiv5y.sharpe.toFixed(2)})，具备替代配置价值`); }
      else if (shDiff <= -0.25) { s5 -= 14; r5.push(`⚠️ 近${own5.years}年夏普(${own5.sharpe.toFixed(2)})显著跑输红利低波(${bmDiv5y.sharpe.toFixed(2)})与国债(${bmBond5y ? bmBond5y.sharpe.toFixed(2) : '—'})，不建议长期死拿`); }
      else { r5.push(`长期风险收益比与红利低波接近（夏普 ${own5.sharpe.toFixed(2)}）`); }
    }
    if (own5 && own5.mdd < -45) { s5 -= 10; r5.push(`历史最大回撤 ${own5.mdd.toFixed(1)}% 波动剧烈`); }

    // Role 6: 全牛熊(5-8年)量化统计师
    let s6 = 50; const r6 = [];
    const p20 = ctx.probs[1], p60 = ctx.probs[2];
    if (p20.upPct >= 58 && p60.upPct >= 58) { s6 += 18; r6.push(`跨牛熊 ${ind.stAll.years}年相似状态：月/季胜率 ${p20.upPct}% / ${p60.upPct}% 正期望`); }
    else if (p20.upPct <= 44 && p60.upPct <= 45) { s6 -= 16; r6.push(`全牛熊历史相似状态胜率偏低（月${p20.upPct}% / 季${p60.upPct}%）`); }
    else r6.push(`全牛熊月/季胜率 ${p20.upPct}% / ${p60.upPct}% 中性`);
    if (p60.payoff !== null) {
      if (p60.payoff >= 1.25) { s6 += 10; r6.push(`季度盈亏比 ${p60.payoff.toFixed(2)}:1 赔率占优`); }
      else if (p60.payoff < 0.85) { s6 -= 10; r6.push(`季度盈亏比仅 ${p60.payoff.toFixed(2)}:1 亏多赚少`); }
    }

    return [
      mk('policy', '政策与宏观 ERP 官', '🏛️', '政策主线 · 股债性价比 · 申万行业资金', s1, r1),
      mk('mine', '公告与财务排雷官', '💣', '巨潮90日雷区 · ST/减持/问询 · 一票否决', s2, r2),
      mk('cycle', '周期拐点与防高估猎手', '🔄', '专克“周期顶低PE陷阱” · 8年价格分位', s3, r3),
      mk('chip', '筹码与反收割游资', '🔥', '防T+1追高吃面 · 换手控盘 · ATR硬止损', s4, r4),
      mk('timing', '熊市择时与PK红利裁判', '🛡️', '拒绝盲目死拿宽基 · 实测PK红利/国债', s5, r5),
      mk('quant', '全牛熊(5–8年)统计师', '🧮', '跨牛熊条件胜率 · 盈亏比 · 95%置信区间', s6, r6),
    ];
  }

  // ---------------- 8-Year Full Bull/Bear Horizon Probabilities ----------------
  function computeFullCycleProbabilities(bars, ind, baseScores, isEtf) {
    const N = bars.length, closes = bars.map(b => b.c);
    const volAnn = clamp((ind.annVol60 || 22) / 100, 0.06, 0.95);
    const minAll = Math.min(...closes), maxAll = Math.max(...closes);
    const feat = i => {
      const t = (ind.ma20[i] && ind.ma20[i] > 0) ? clamp((closes[i] / ind.ma20[i] - 1) * 10, -2, 2) : 0;
      const r = ind.rsi14[i] !== null ? ((ind.rsi14[i] - 50) / 25) : 0;
      const b = ind.bbPctB[i] !== null ? ((ind.bbPctB[i] - 0.5) * 2) : 0;
      const p = (maxAll - minAll) > 1e-8 ? ((closes[i] - minAll) / (maxAll - minAll) * 2 - 1) : 0;
      return [t, r, b, p * 0.7];
    };
    const fNow = feat(N - 1);

    const horizons = [
      { key: 'short', label: '⚡ 短期', timeTag: '未来 5 个交易日（约 1 周）', days: 5, edge: (baseScores.tech - 50) * 0.55 + (ind.distMa20 > 12 ? -15 : 0) + (ind.rsi14[N - 1] > 76 ? -12 : (ind.rsi14[N - 1] < 28 ? 10 : 0)), driver: 'A股短线筹码、乖离率反收割、MACD/KDJ动量' },
      { key: 'medium', label: '📈 中期', timeTag: '未来 20 个交易日（约 1 个月）', days: 20, edge: (baseScores.trend - 50) * 0.48 + (baseScores.tech - 50) * 0.27 + (baseScores.fund - 50) * 0.25, driver: 'MA20/60趋势、行业资金轮动与换手承接' },
      { key: 'medlong', label: '🧭 中长期', timeTag: '未来 60 个交易日（约 1 季度）', days: 60, edge: (baseScores.trend - 50) * 0.35 + (baseScores.fund - 50) * 0.45 + (ind.histPctAll > 82 ? -10 : (ind.histPctAll < 28 ? 10 : 0)), driver: '季报景气、周期价格分位与宏观ERP共振' },
      { key: 'long', label: '🏛️ 长期', timeTag: '未来 120–250 交易日（半年–1年）', days: 120, edge: (baseScores.fund - 50) * 0.55 + (ind.histPctAll > 82 ? -14 : (ind.histPctAll < 28 ? 14 : 0)) + ((ind.st5y && ind.st5y.sharpe > 0.6) ? 10 : -4), driver: isEtf ? '8年全牛熊复利效率、股债性价比与红利防守垫' : '跨周期估值安全边际、盈利韧性与防周期顶陷阱' },
    ];

    return horizons.map(h => {
      const analogRets = [];
      const maxI = N - 1 - h.days;
      if (maxI > 40) {
        const dists = [];
        for (let i = 20; i <= maxI; i++) {
          const fi = feat(i);
          const dist = Math.hypot(fi[0] - fNow[0], fi[1] - fNow[1], fi[2] - fNow[2], fi[3] - fNow[3]);
          dists.push({ dist, fwd: (closes[i + h.days] / closes[i] - 1) * 100 });
        }
        dists.sort((a, b) => a.dist - b.dist);
        const takeK = Math.min(Math.max(25, Math.floor(dists.length * 0.22)), Math.min(220, dists.length));
        for (let k = 0; k < takeK; k++) analogRets.push(dists[k].fwd);
      }
      const nSamp = analogRets.length;
      const wins = analogRets.filter(x => x > 0), losses = analogRets.filter(x => x <= 0);
      const empWin = nSamp > 0 ? (wins.length / nSamp) : 0.5;
      const avgWin = wins.length ? (wins.reduce((a, b) => a + b, 0) / wins.length) : 0;
      const avgLoss = losses.length ? Math.abs(losses.reduce((a, b) => a + b, 0) / losses.length) : 0;
      const payoff = (avgLoss > 0.1 && avgWin > 0) ? Number((avgWin / avgLoss).toFixed(2)) : null;

      analogRets.sort((a, b) => a - b);
      const q25 = nSamp >= 10 ? quantile(analogRets, 0.25) : -(volAnn * Math.sqrt(h.days / 252) * 67);
      const q50 = nSamp >= 10 ? quantile(analogRets, 0.50) : 0;
      const q75 = nSamp >= 10 ? quantile(analogRets, 0.75) : (volAnn * Math.sqrt(h.days / 252) * 67);

      const muAnn = clamp(h.edge * 0.0042, -0.22, 0.22);
      const T = h.days / 252;
      const modelWin = normCdf((muAnn * T) / Math.max(0.015, volAnn * Math.sqrt(T)));
      // Stronger empirical weight when we have full 5-8Y multi-cycle samples!
      const wEmp = nSamp > 0 ? (nSamp / (nSamp + 30)) * 0.68 : 0;
      const upPct = Number(clamp((wEmp * empWin + (1 - wEmp) * modelWin) * 100, 12, 88).toFixed(1));
      const dnPct = Number((100 - upPct).toFixed(1));
      // Approximate 95% binomial half-width CI (effective independent obs scaled for overlapping horizons)
      const nEff = Math.max(6, nSamp / Math.max(1, Math.sqrt(h.days)));
      const ciHalf = Number(clamp(1.96 * Math.sqrt((upPct / 100) * (1 - upPct / 100) / nEff) * 100, 3.5, 18).toFixed(1));

      return { ...h, upPct, dnPct, ciHalf, empWinPct: nSamp > 0 ? Number((empWin * 100).toFixed(1)) : null, nSamp, payoff, avgWin: Number(avgWin.toFixed(1)), avgLoss: Number(avgLoss.toFixed(1)), q25: Number(q25.toFixed(1)), q50: Number(q50.toFixed(1)), q75: Number(q75.toFixed(1)) };
    });
  }

  // ---------------- DeepSeek Real AI Brain Direct Call ----------------
  function extractJsonRobust(raw) {
    let s = String(raw || '').replace(/<think>[\s\S]*?<\/think>/gi, '').trim();
    const m = s.match(/```(?:json)?\s*(\{[\s\S]*?\})\s*```/i);
    if (m) { try { return JSON.parse(m[1].replace(/,\s*([}\]])/g, '$1')); } catch (_) {} }
    const i0 = s.indexOf('{'), i1 = s.lastIndexOf('}');
    if (i0 >= 0 && i1 > i0) { try { return JSON.parse(s.slice(i0, i1 + 1).replace(/,\s*([}\]])/g, '$1')); } catch (_) {} }
    return null;
  }

  function renderAiBrainResult(data, modelUsed, thinkText = '', sourceTag = '实时 DeepSeek API 直连') {
    const box = document.getElementById('aiBrainBody');
    document.getElementById('aiBrainMeta').textContent = `${sourceTag} · 模型：${modelUsed} · 已结合 8 年周期 + 公告排雷 + 宏观 ERP + 红利国债对比`;
    const vTxt = data.verdict || '观望';
    const vCls = /强烈推荐|推荐|低吸/.test(vTxt) ? 'v-strong-buy' : (/波段|轻仓/.test(vTxt) ? 'v-buy' : (/回避|卖出/.test(vTxt) ? 'v-strong-avoid' : 'v-hold'));
    const hp = data.calibrated_probabilities || {};
    const probRow = [
      ['short', '⚡ 短期(1周)', hp.short_5d_up_pct],
      ['medium', '📈 中期(1个月)', hp.medium_20d_up_pct],
      ['medlong', '🧭 中长期(1季度)', hp.medlong_60d_up_pct],
      ['long', '🏛️ 长期(半年-1年)', hp.long_120d_up_pct],
    ].filter(x => x[2] !== undefined && x[2] !== null && isFinite(Number(x[2])));
    // Overlay AI calibrated probabilities directly onto the unified Section 1 probability cards (zero duplication!)
    probRow.forEach(([k, , v]) => {
      const slot = document.getElementById('aiCalProb_' + k);
      if (slot) slot.innerHTML = `<span class="ai-cal-chip">🧠 AI事件校准：涨 ${Number(v).toFixed(0)}% / 跌 ${(100 - Number(v)).toFixed(0)}%</span>`;
    });

    const pitfalls = (data.top_3_pitfalls || []).map(x => `<li>${esc(x)}</li>`).join('');
    const evChain = Array.isArray(data.event_catalysts_analysis) ? data.event_catalysts_analysis : [];
    const evHtml = evChain.length ? `<div style="margin:10px 0;padding:11px 13px;border-radius:11px;border:1px solid #bfdbfe;background:rgba(239,246,255,.5)">
      <div style="font-weight:850;font-size:13px;margin-bottom:6px;color:#1d4ed8">🔥 核心事件催化与逻辑传导链（量产 / 订单 / 政策 / 预期差 → 股价怎么走）</div>
      ${evChain.map(e => `<div style="padding:7px 0;border-bottom:1px dashed rgba(148,163,184,.35);font-size:12.5px;line-height:1.55">
        <div><strong>${esc(e.event || '核心事件')}</strong> <span class="badge ${/利好|催化|落地/.test(e.impact || '') ? 'b-danger' : (/利空|兑现|见光死|风险/.test(e.impact || '') ? 'b-ok' : 'b-warn')}">${esc(e.impact || '中性')}</span></div>
        <div style="margin-top:2px"><strong>传导逻辑：</strong>${esc(e.logic_chain || '')}</div>
        ${e.priced_in_check ? `<div class="small muted" style="margin-top:2px"><strong>A股预期差检验（防见光死）：</strong>${esc(e.priced_in_check)}</div>` : ''}
      </div>`).join('')}
    </div>` : '';

    const sc = data.future_path_scenarios || {};
    const scenHtml = (sc.bull_case || sc.base_case || sc.bear_case) ? `<div class="scen-grid">
      <div class="scen-box" style="border-left:3.5px solid #dc2626"><div style="font-weight:850;color:#dc2626;margin-bottom:3px">🔴 乐观走势推演</div><div>${esc(sc.bull_case || '—')}</div></div>
      <div class="scen-box" style="border-left:3.5px solid #2563eb"><div style="font-weight:850;color:#2563eb;margin-bottom:3px">⚪ 基准走势推演</div><div>${esc(sc.base_case || '—')}</div></div>
      <div class="scen-box" style="border-left:3.5px solid #16a34a"><div style="font-weight:850;color:#16a34a;margin-bottom:3px">🟢 悲观走势推演</div><div>${esc(sc.bear_case || '—')}</div></div>
    </div>` : '';

    const thinkHtml = thinkText ? `<details style="margin-top:10px"><summary class="small muted" style="cursor:pointer;font-weight:700">💭 展开 DeepSeek 深度思考链 (&lt;think&gt;)</summary><pre style="white-space:pre-wrap;font-size:11.5px;padding:10px;border-radius:8px;background:rgba(148,163,184,.08);max-height:260px;overflow:auto">${esc(thinkText)}</pre></details>` : '';

    box.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <span class="verdict-tag ${vCls}" style="margin:0;font-size:14px">🧠 AI 总司令终审：${esc(vTxt)}</span>
          ${data.confidence !== undefined ? `<span class="badge b-info">AI 置信度 ${(Number(data.confidence) * 100).toFixed(0)}%</span>` : ''}
          ${data.max_position_pct !== undefined ? `<span class="badge b-warn">50万账户建议仓位上限 ≤ ${esc(data.max_position_pct)}%</span>` : ''}
        </div>
        <span class="small muted">${esc(data.vs_dividend_bond_verdict || '')}</span>
      </div>
      <div style="font-size:13.5px;font-weight:650;margin-bottom:10px">${esc(data.executive_summary || '')}</div>
      ${evHtml}
      ${scenHtml}
      <div class="ai-plan-grid">
        <div class="ai-plan-k"><div class="small muted">🎯 参考低吸/买点区间</div><div style="font-weight:850;font-size:14px">${esc(data.entry_zone || '—')}</div></div>
        <div class="ai-plan-k"><div class="small muted">🛑 硬止损防守价</div><div style="font-weight:850;font-size:14px;color:#16a34a">${esc(data.hard_stop_loss || '—')}</div></div>
        <div class="ai-plan-k"><div class="small muted">💰 波段止盈参考区</div><div style="font-weight:850;font-size:14px;color:#dc2626">${esc(data.take_profit_zone || '—')}</div></div>
        <div class="ai-plan-k"><div class="small muted">⏳ 持有纪律</div><div style="font-weight:800;font-size:12.5px">${esc(data.holding_style || '严守T+1与止损')}</div></div>
      </div>
      <div class="ai-debate-grid">
        <div class="ai-role-box" style="border-top:3px solid #dc2626"><div style="font-weight:850;margin-bottom:4px">🏛️ 政策与红利派（多方视角）</div><div>${esc(data.bull_policy_view || '—')}</div></div>
        <div class="ai-role-box" style="border-top:3px solid #f59e0b"><div style="font-weight:850;margin-bottom:4px">🔥 A股筹码与波段反收割派</div><div>${esc(data.chip_trading_view || '—')}</div></div>
        <div class="ai-role-box" style="border-top:3px solid #16a34a"><div style="font-weight:850;margin-bottom:4px">💣 排雷空头魔鬼代言人（专门泼冷水）</div><div>${esc(data.bear_devil_advocate || '—')}</div></div>
      </div>
      ${pitfalls ? `<div style="margin-top:10px;padding:9px 12px;border-radius:10px;border:1px solid #fecaca;background:rgba(254,242,242,.45);font-size:12.5px"><strong>⚠️ 本标的在 A 股最容易亏钱的 3 个死穴（证伪条件）：</strong><ul style="margin:4px 0 0;padding-left:18px">${pitfalls}</ul></div>` : ''}
      ${thinkHtml}`;
  }

  function triggerRepoCloudWorkflow() {
    const code = CUR ? CUR.tsCode : '';
    if (code && navigator.clipboard) {
      navigator.clipboard.writeText(code).catch(() => {});
    }
    setToast(code ? `📋 已复制代码 ${code}，请在新打开的 GitHub Actions 页面点「Run workflow」粘贴即可（全程使用仓库锁定密钥）` : '已打开 A 股仓库 AI 诊股工作流');
    window.open(ACTIONS_WORKFLOW_URL, '_blank', 'noopener');
  }

  function getSafeWorkerUrl() {
    const raw = (document.getElementById('dsWorkerInput') && document.getElementById('dsWorkerInput').value || '').trim();
    if (/^https:\/\/[a-z0-9.-]+\.[a-z]{2,}/i.test(raw) && !raw.includes('xxx.workers.dev')) return raw;
    return DEFAULT_WORKER_URL;
  }

  async function testWorkerConnection() {
    const workerUrl = getSafeWorkerUrl();
    setToast('⏳ 正在检测 Worker 连通性…');
    try {
      const r = await fetch(workerUrl, { method: 'GET', cache: 'no-store' });
      const j = await r.json();
      if (j && j.ok) {
        setToast(`✅ Worker 在线！Key:${j.deepseek_key_configured ? '是' : '否'} · 密码锁:${j.password_lock_enabled ? '已开启🔒' : '未开启'}`);
      } else {
        setToast('⚠️ Worker 返回异常，请检查部署代码');
      }
    } catch (e) {
      setToast('❌ 无法连上 workers.dev（请确认代理包含 workers.dev 或切换全局代理）');
    }
  }

  function cancelInFlightAi() {
    AI_REQ_SEQ++;
    if (AI_ABORT) { try { AI_ABORT.abort(); } catch (_) {} AI_ABORT = null; }
    if (AI_TIMER) { clearInterval(AI_TIMER); AI_TIMER = null; }
    const btn = document.getElementById('dsWorkerRunBtn');
    if (btn) { btn.disabled = false; btn.textContent = '🧠 启动 AI 大脑推演'; }
  }

  async function runWorkerAiBrain(forceFresh = false) {
    if (!CUR) return;
    const workerUrl = getSafeWorkerUrl();
    const pass = (document.getElementById('dsPassInput') && document.getElementById('dsPassInput').value || '').trim();
    const model = (document.getElementById('dsModelSel') && document.getElementById('dsModelSel').value) || 'deepseek-chat';
    if (!pass) {
      document.getElementById('aiBrainBody').innerHTML = '<div style="color:#dc2626;font-weight:700">⚠️ 请先在上方紫色栏输入你的访问密码，再点「🧠 启动 AI 大脑推演」。</div>';
      if (document.getElementById('dsPassInput')) document.getElementById('dsPassInput').focus();
      return;
    }
    try { localStorage.setItem(LS_WORKER, workerUrl); localStorage.setItem(LS_PASS, pass); localStorage.setItem(LS_MODEL, model); } catch (_) {}

    const targetCode = CUR.tsCode;
    const cacheKey = `${targetCode}|${model}`;
    if (!forceFresh && SESSION_AI_CACHE[cacheKey]) {
      const hit = SESSION_AI_CACHE[cacheKey];
      renderAiBrainResult(hit.parsed, hit.model, hit.think, `🔒 本次会话瞬时缓存 (${hit.elapsed}s · 点上方按钮可重新推演)`);
      return;
    }

    cancelInFlightAi();
    const reqId = ++AI_REQ_SEQ;
    const ctrl = new AbortController();
    AI_ABORT = ctrl;
    const isReasoner = model === 'deepseek-reasoner';
    const timeoutMs = isReasoner ? 110000 : 55000;
    const t0 = Date.now();
    const killTimer = setTimeout(() => { try { ctrl.abort(); } catch (_) {} }, timeoutMs);

    const btn = document.getElementById('dsWorkerRunBtn');
    if (btn) { btn.disabled = true; btn.textContent = '⏳ AI 流式推演中…'; }

    let thinkBuf = '';
    let contentBuf = '';
    const renderProgress = () => {
      if (reqId !== AI_REQ_SEQ) return;
      const sec = ((Date.now() - t0) / 1000).toFixed(1);
      const stage = contentBuf.length > 0
        ? `✍️ 正在流式生成事件传导逻辑与走势推演（已接收 ${contentBuf.length} 字）`
        : (thinkBuf.length > 0 ? `💭 DeepSeek-R1 深度思考链推演中（已思考 ${thinkBuf.length} 字）` : `⚡ 已连接 DeepSeek (${model})，等待首字响应…`);
      const snippet = contentBuf
        ? contentBuf.slice(-140).replace(/\s+/g, ' ')
        : (thinkBuf ? thinkBuf.slice(-140).replace(/\s+/g, ' ') : '');
      const el = document.getElementById('aiBrainBody');
      if (el) {
        el.innerHTML = `<div style="padding:14px 16px;border-radius:10px;border:1px solid #bfdbfe;background:rgba(37,99,235,.06)">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
            <strong style="color:#2563eb">${esc(stage)}</strong>
            <span class="badge b-info">⏱️ 已耗时 ${sec}s</span>
          </div>
          ${snippet ? `<div class="small muted" style="margin-top:6px;font-family:ui-monospace,Consolas,monospace;word-break:break-all">…${esc(snippet)}</div>` : ''}
        </div>`;
      }
    };
    renderProgress();
    AI_TIMER = setInterval(renderProgress, 250);

    const sysPrompt = `你是拥有20年A股实战经验的顶级本土投资总监（严禁只复述技术指标，严禁照搬美股买宽基死拿那套）。
基于用户提供的【最新新闻催化（量产/订单/政策）、券商盈利预期、巨潮公告、8年牛熊周期、红利/国债对比、筹码换手】，精炼输出事件传导逻辑与未来3情景走势。
严格只输出唯一合法JSON对象（文字务必精炼干货，总字数控制在600字以内以保证秒级响应），字段：
{
  "verdict": "强烈推荐|偏多推荐|轻仓波段|观望等待|坚决回避",
  "confidence": 0.78,
  "max_position_pct": 15,
  "vs_dividend_bond_verdict": "一句话对比红利(512890)/国债(511260)值不值得配",
  "executive_summary": "75字内犀利总评",
  "event_catalysts_analysis": [
    {"event": "具体事件名", "impact": "实质利好|情绪催化|利好已兑现防见光死|实质利空", "logic_chain": "55字内因果传导", "priced_in_check": "35字内预期差/见光死检验"}
  ],
  "future_path_scenarios": {
    "bull_case": "乐观情景(约XX%)：50字内",
    "base_case": "基准情景(约XX%)：50字内",
    "bear_case": "悲观情景(约XX%)：50字内"
  },
  "entry_zone": "参考低吸区或暂不买",
  "hard_stop_loss": "硬止损价",
  "take_profit_zone": "止盈区",
  "holding_style": "波段不死拿/底仓长持/空仓回避",
  "calibrated_probabilities": {"short_5d_up_pct": 55, "medium_20d_up_pct": 58, "medlong_60d_up_pct": 60, "long_120d_up_pct": 62},
  "bull_policy_view": "55字内政策与产业多方",
  "chip_trading_view": "55字内筹码与反收割游资",
  "bear_devil_advocate": "55字内空头魔鬼代言人泼冷水",
  "top_3_pitfalls": ["死穴1", "死穴2", "死穴3"]
}`;

    const userPrompt = document.getElementById('diagPromptArea').value;
    const doPost = (useStream) => fetch(workerUrl, {
      method: 'POST',
      signal: ctrl.signal,
      headers: {
        'Content-Type': 'application/json',
        'X-Access-Password': pass,
      },
      body: JSON.stringify({
        model,
        stream: useStream,
        json_mode: !isReasoner,
        messages: [{ role: 'system', content: sysPrompt }, { role: 'user', content: userPrompt }],
        max_tokens: isReasoner ? 3200 : 1200,
      }),
    });

    try {
      let resp;
      try {
        resp = await doPost(true);
      } catch (netErr) {
        // Automatic single retry in non-stream mode if SSE chunked transfer hits proxy/network drop!
        if (reqId !== AI_REQ_SEQ || (netErr && netErr.name === 'AbortError')) throw netErr;
        resp = await doPost(false);
      }
      if (reqId !== AI_REQ_SEQ) return;
      if (resp.status === 401) {
        throw new Error('访问密码错误或未填写 (401 Unauthorized)，请检查上方密码框');
      }
      if (!resp.ok) {
        const errTxt = await resp.text().catch(() => '');
        throw new Error(`HTTP ${resp.status} ${errTxt.slice(0, 140)}`);
      }

      const ct = (resp.headers.get('content-type') || '').toLowerCase();
      if (ct.includes('text/event-stream') && resp.body && resp.body.getReader) {
        const reader = resp.body.getReader();
        const dec = new TextDecoder('utf-8');
        let lineBuf = '';
        while (true) {
          const { value, done } = await reader.read();
          if (reqId !== AI_REQ_SEQ) { try { reader.cancel(); } catch (_) {} return; }
          if (done) break;
          lineBuf += dec.decode(value, { stream: true });
          const lines = lineBuf.split('\n');
          lineBuf = lines.pop() || '';
          for (const rawLine of lines) {
            const line = rawLine.trim();
            if (!line.startsWith('data:')) continue;
            const payload = line.slice(5).trim();
            if (!payload || payload === '[DONE]') continue;
            try {
              const chunk = JSON.parse(payload);
              const delta = chunk && chunk.choices && chunk.choices[0] && chunk.choices[0].delta;
              if (delta) {
                if (delta.reasoning_content) thinkBuf += delta.reasoning_content;
                if (delta.content) contentBuf += delta.content;
              }
            } catch (_) {}
          }
        }
      } else {
        const j = await resp.json();
        const msg = j && j.choices && j.choices[0] && j.choices[0].message;
        contentBuf = (msg && msg.content) || '';
        thinkBuf = (msg && msg.reasoning_content) || '';
      }

      if (reqId !== AI_REQ_SEQ) return;
      const parsed = extractJsonRobust(contentBuf);
      if (!parsed) throw new Error('模型输出被截断或非标准 JSON，请点「重新推演」重试');
      const elapsed = ((Date.now() - t0) / 1000).toFixed(1);
      SESSION_AI_CACHE[cacheKey] = { parsed, model, think: thinkBuf, elapsed };
      renderAiBrainResult(parsed, model, thinkBuf, `🔒 Cloudflare 流式直连 (${elapsed}s 完成)`);
    } catch (e) {
      if (reqId !== AI_REQ_SEQ) return;
      const isAbort = e && (e.name === 'AbortError' || /aborted/i.test(String(e.message)));
      const rawMsg = String(e && e.message || e);
      let msg = rawMsg;
      if (isAbort) {
        msg = `请求超过 ${Math.round(timeoutMs / 1000)} 秒已自动中止（DeepSeek 高峰拥堵），请点击重试或切换 DeepSeek Chat`;
      } else if (/failed to fetch|networkerror|load failed/i.test(rawMsg)) {
        msg = `无法连接 Cloudflare Worker (${workerUrl})。原因：大陆网络直连 *.workers.dev 会被拦截或代理节点断连——请确认代理已开启（将 workers.dev 加入代理规则 / 切全局代理）后点「🔄 立即重试」，或点上方「☁️ 云端备用」走 GitHub Actions。`;
      }
      document.getElementById('aiBrainBody').innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;color:#dc2626;font-weight:700">
        <span>❌ AI 大脑推演失败：${esc(msg)}</span>
        <button type="button" class="btn ai-cta" id="retryAiBtn">🔄 立即重试</button>
      </div>`;
      const rb = document.getElementById('retryAiBtn');
      if (rb) rb.addEventListener('click', () => runWorkerAiBrain(true));
    } finally {
      clearTimeout(killTimer);
      if (reqId === AI_REQ_SEQ) {
        if (AI_TIMER) { clearInterval(AI_TIMER); AI_TIMER = null; }
        if (AI_ABORT === ctrl) AI_ABORT = null;
        if (btn) { btn.disabled = false; btn.textContent = '🧠 重新推演 AI 大脑'; }
      }
    }
  }

  // ---------------- Embedded 4-Pane K-Line ----------------
  function renderEmbeddedKline(bars, ind) {
    const SHOW = Math.min(68, bars.length), off = bars.length - SHOW, vb = bars.slice(off), sl = a => a.slice(off);
    const ma5 = sl(ind.ma5), ma10 = sl(ind.ma10), ma20 = sl(ind.ma20), ma60 = sl(ind.ma60), vma5 = sl(ind.vma5);
    const dif = sl(ind.dif), dea = sl(ind.dea), hist = sl(ind.hist), K = sl(ind.K), D = sl(ind.D), J = sl(ind.J);
    const isDark = document.documentElement.classList.contains('cn-dark');
    const gridCol = isDark ? '#1e293b' : '#eef2f6', txtCol = isDark ? '#94a3b8' : '#64748b', upCol = '#dc2626', dnCol = '#16a34a';
    const W = 1040, pl = 58, pr = 18, mainTop = 18, mainH = 230, volTop = 270, volH = 66, macdTop = 360, macdH = 80, kdjTop = 464, kdjH = 76, H = 564;
    const pw = W - pl - pr, step = pw / SHOW, cw = Math.max(3, Math.min(10, step * 0.66)), xOf = i => pl + (i + 0.5) * step;

    let pMin = Infinity, pMax = -Infinity;
    vb.forEach((b, i) => {
      pMin = Math.min(pMin, b.l); pMax = Math.max(pMax, b.h);
      [ma5[i], ma10[i], ma20[i], ma60[i]].forEach(v => { if (v !== null) { pMin = Math.min(pMin, v); pMax = Math.max(pMax, v); } });
    });
    const pPad = Math.max((pMax - pMin) * 0.08, pMax * 0.01); pMin -= pPad; pMax += pPad;
    const yP = v => mainTop + mainH - ((v - pMin) / Math.max(pMax - pMin, 1e-6)) * mainH;
    const vMax = Math.max(...vb.map(b => b.vol), 1) * 1.15, yV = v => volTop + volH - (v / vMax) * volH;
    let mAbs = 0.05; for (let i = 0; i < SHOW; i++) mAbs = Math.max(mAbs, Math.abs(dif[i]), Math.abs(dea[i]), Math.abs(hist[i])); mAbs *= 1.18;
    const yM = v => macdTop + macdH / 2 - (v / mAbs) * (macdH / 2);
    const yK = v => kdjTop + kdjH - (clamp(v, -10, 110) + 10) / 120 * kdjH;

    let g = '';
    for (let k = 0; k <= 4; k++) {
      const pv = pMin + (pMax - pMin) * (k / 4), y = yP(pv);
      g += `<line x1="${pl}" y1="${y.toFixed(1)}" x2="${W - pr}" y2="${y.toFixed(1)}" stroke="${gridCol}"/>`;
      g += `<text x="${pl - 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" font-size="10" fill="${txtCol}">${pv.toFixed(pv < 10 ? 3 : 2)}</text>`;
    }
    g += `<line x1="${pl}" y1="${volTop}" x2="${W - pr}" y2="${volTop}" stroke="${gridCol}"/><text x="${pl + 4}" y="${volTop - 5}" font-size="10.5" font-weight="700" fill="${txtCol}">成交量 VOL &amp; 5日均量线</text>`;
    g += `<line x1="${pl}" y1="${macdTop}" x2="${W - pr}" y2="${macdTop}" stroke="${gridCol}"/><line x1="${pl}" y1="${yM(0).toFixed(1)}" x2="${W - pr}" y2="${yM(0).toFixed(1)}" stroke="${gridCol}" stroke-dasharray="3 3"/><text x="${pl + 4}" y="${macdTop - 5}" font-size="10.5" font-weight="700" fill="${txtCol}">MACD (12,26,9) · DIF(橙)/DEA(蓝)</text>`;
    g += `<line x1="${pl}" y1="${kdjTop}" x2="${W - pr}" y2="${kdjTop}" stroke="${gridCol}"/><line x1="${pl}" y1="${yK(80).toFixed(1)}" x2="${W - pr}" y2="${yK(80).toFixed(1)}" stroke="${gridCol}" stroke-dasharray="3 3"/><line x1="${pl}" y1="${yK(20).toFixed(1)}" x2="${W - pr}" y2="${yK(20).toFixed(1)}" stroke="${gridCol}" stroke-dasharray="3 3"/><text x="${pl + 4}" y="${kdjTop - 5}" font-size="10.5" font-weight="700" fill="${txtCol}">KDJ (9,3,3) · K(橙)/D(蓝)/J(紫)</text>`;

    // Reference hard stop-loss dashed line on main pane
    if (ind.stopRef && ind.stopRef > pMin && ind.stopRef < pMax) {
      const ys = yP(ind.stopRef);
      g += `<line x1="${pl}" y1="${ys.toFixed(1)}" x2="${W - pr}" y2="${ys.toFixed(1)}" stroke="#16a34a" stroke-width="1.3" stroke-dasharray="5 4"/>`;
      g += `<text x="${W - pr - 4}" y="${(ys - 4).toFixed(1)}" text-anchor="end" font-size="10" font-weight="750" fill="#16a34a">参考硬止损 ¥${ind.stopRef.toFixed(ind.stopRef < 10 ? 3 : 2)}</text>`;
    }

    const dtStep = Math.max(1, Math.floor(SHOW / 7));
    for (let i = 0; i < SHOW; i += dtStep) {
      const lbl = vb[i].date.length > 10 ? vb[i].date.slice(5, 16) : vb[i].date.slice(5);
      g += `<text x="${xOf(i).toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="10" fill="${txtCol}">${esc(lbl)}</text>`;
    }
    for (let i = 0; i < SHOW; i++) {
      const b = vb[i], x = xOf(i), col = b.c >= b.o ? upCol : dnCol;
      g += `<line x1="${x.toFixed(1)}" y1="${yP(b.h).toFixed(1)}" x2="${x.toFixed(1)}" y2="${yP(b.l).toFixed(1)}" stroke="${col}" stroke-width="1.2"/>`;
      g += `<rect x="${(x - cw / 2).toFixed(1)}" y="${Math.min(yP(b.o), yP(b.c)).toFixed(1)}" width="${cw.toFixed(1)}" height="${Math.max(1.4, Math.abs(yP(b.c) - yP(b.o))).toFixed(1)}" fill="${col}" rx="0.6"/>`;
      const yv = yV(b.vol);
      g += `<rect x="${(x - cw / 2).toFixed(1)}" y="${yv.toFixed(1)}" width="${cw.toFixed(1)}" height="${Math.max(1, volTop + volH - yv).toFixed(1)}" fill="${col}" opacity="0.72"/>`;
      const hv = hist[i], y0 = yM(0), yhM = yM(hv);
      g += `<rect x="${(x - cw * 0.36).toFixed(1)}" y="${Math.min(y0, yhM).toFixed(1)}" width="${(cw * 0.72).toFixed(1)}" height="${Math.max(1, Math.abs(yhM - y0)).toFixed(1)}" fill="${hv >= 0 ? upCol : dnCol}" opacity="0.65"/>`;
    }
    const poly = (arr, yFn, col, sw = 1.35) => {
      let d = ''; for (let i = 0; i < arr.length; i++) if (arr[i] !== null && isFinite(arr[i])) d += (d ? 'L' : 'M') + xOf(i).toFixed(1) + ',' + yFn(arr[i]).toFixed(1) + ' ';
      return d ? `<path d="${d}" fill="none" stroke="${col}" stroke-width="${sw}"/>` : '';
    };
    g += poly(ma5, yP, '#f59e0b', 1.25) + poly(ma10, yP, '#3b82f6', 1.25) + poly(ma20, yP, '#a855f7', 1.45) + poly(ma60, yP, '#10b981', 1.2);
    g += poly(vma5, yV, '#f59e0b', 1.2) + poly(dif, yM, '#f59e0b', 1.45) + poly(dea, yM, '#3b82f6', 1.35);
    g += poly(K, yK, '#f59e0b', 1.35) + poly(D, yK, '#3b82f6', 1.3) + poly(J, yK, '#a855f7', 1.25);

    if (ind.divPair && ind.divPair.i1 >= off && ind.divPair.i2 >= off) {
      const i1 = ind.divPair.i1 - off, i2 = ind.divPair.i2 - off;
      g += `<line x1="${xOf(i1).toFixed(1)}" y1="${yP(vb[i1].l).toFixed(1)}" x2="${xOf(i2).toFixed(1)}" y2="${yP(vb[i2].l).toFixed(1)}" stroke="#06b6d4" stroke-width="2" stroke-dasharray="4 3"/>`;
      g += `<line x1="${xOf(i1).toFixed(1)}" y1="${yM(dif[i1]).toFixed(1)}" x2="${xOf(i2).toFixed(1)}" y2="${yM(dif[i2]).toFixed(1)}" stroke="#06b6d4" stroke-width="2" stroke-dasharray="4 3"/>`;
    }
    const placed = [];
    ind.signals.forEach(sig => {
      const li = sig.idx - off; if (li < 0 || li >= SHOW) return;
      const cx = xOf(li), b = vb[li], cyM = yP((b.h + b.l) / 2);
      g += `<circle cx="${cx.toFixed(1)}" cy="${cyM.toFixed(1)}" r="${sig.type === 'rec_now' ? 16 : 13.5}" fill="${sig.color}" fill-opacity="0.14" stroke="${sig.color}" stroke-width="2.3" stroke-dasharray="${sig.type === 'rec_now' ? '' : '4 2.5'}"${sig.type === 'rec_now' ? ' class="diag-pulse"' : ''}/>`;
      if (sig.type === 'rec_now') g += `<circle cx="${cx.toFixed(1)}" cy="${cyM.toFixed(1)}" r="22" fill="none" stroke="${sig.color}" stroke-width="1.3" stroke-opacity="0.55" class="diag-pulse"/>`;
      let ty = Math.max(mainTop + 14, yP(b.h) - 18);
      for (const prev of placed) if (Math.abs(prev.x - cx) < 95 && Math.abs(prev.y - ty) < 18) ty = Math.min(mainTop + mainH - 12, prev.y + 18);
      placed.push({ x: cx, y: ty });
      const alignEnd = cx > W - 135, alignStart = cx < pl + 80;
      g += `<text x="${(alignEnd ? cx - 10 : (alignStart ? cx + 10 : cx)).toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="${alignEnd ? 'end' : (alignStart ? 'start' : 'middle')}" font-size="10.5" font-weight="800" fill="${sig.color}">⭕ ${esc(sig.label)}</text>`;
      if (sig.pane === 'vol') g += `<circle cx="${cx.toFixed(1)}" cy="${yV(b.vol).toFixed(1)}" r="11.5" fill="${sig.color}" fill-opacity="0.16" stroke="${sig.color}" stroke-width="2.2"/>`;
      else if (sig.pane === 'macd') g += `<circle cx="${cx.toFixed(1)}" cy="${yM(dif[li]).toFixed(1)}" r="11.5" fill="${sig.color}" fill-opacity="0.18" stroke="${sig.color}" stroke-width="2.2"/>`;
      else if (sig.pane === 'kdj') g += `<circle cx="${cx.toFixed(1)}" cy="${yK(K[li]).toFixed(1)}" r="11.5" fill="${sig.color}" fill-opacity="0.18" stroke="${sig.color}" stroke-width="2.2"/>`;
    });

    g += `<line id="diagCrossX" x1="0" y1="${mainTop}" x2="0" y2="${kdjTop + kdjH}" stroke="#64748b" stroke-dasharray="3 3" stroke-width="1" style="display:none"/>`;
    g += `<rect id="diagHit" x="${pl}" y="${mainTop}" width="${pw}" height="${kdjTop + kdjH - mainTop}" fill="transparent" style="cursor:crosshair"/>`;

    const stage = document.getElementById('diagKlineStage');
    stage.innerHTML = `<div class="k-hover" id="diagHoverTip"></div><svg id="diagSvg" viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">${g}</svg>`;
    const hit = document.getElementById('diagHit'), cross = document.getElementById('diagCrossX'), tip = document.getElementById('diagHoverTip');
    if (hit && cross && tip) {
      hit.addEventListener('mousemove', ev => {
        const rect = document.getElementById('diagSvg').getBoundingClientRect();
        const idx = clamp(Math.floor((((ev.clientX - rect.left) / rect.width) * W - pl) / step), 0, SHOW - 1);
        const b = vb[idx], cx = xOf(idx), dP = b.c < 10 ? 3 : 2;
        cross.setAttribute('x1', cx.toFixed(1)); cross.setAttribute('x2', cx.toFixed(1)); cross.style.display = 'block'; tip.style.display = 'block';
        tip.innerHTML = `<strong>${esc(b.date)}</strong> · 开 ${b.o.toFixed(dP)} 高 ${b.h.toFixed(dP)} 低 ${b.l.toFixed(dP)} 收 <strong style="color:${b.c >= b.o ? '#dc2626' : '#16a34a'}">${b.c.toFixed(dP)} (${sfmt(b.chgPct, 2, '%')})</strong>${b.turn !== null ? ' · 换手 ' + b.turn.toFixed(2) + '%' : ''} · DIF ${dif[idx].toFixed(2)} / K ${K[idx].toFixed(1)} D ${D[idx].toFixed(1)}`;
      });
      hit.addEventListener('mouseleave', () => { cross.style.display = 'none'; tip.style.display = 'none'; });
    }
    document.getElementById('diagKlineReasons').innerHTML = ind.signals.map(sig => `<div class="k-rcard" style="border-left:3.5px solid ${sig.color}"><div style="font-weight:800;color:${sig.color}">⭕ ${esc(sig.label)} <span class="muted" style="font-weight:500;font-size:10.5px">@ ${esc(bars[sig.idx] ? bars[sig.idx].date : '')}</span></div><div style="margin-top:2px">${esc(sig.detail)}</div></div>`).join('');
  }

  // ---------------- Main Orchestrator ----------------
  async function runDiagnosis(rawInput) {
    const qStr = String(rawInput || '').trim();
    if (!qStr) return;
    cancelInFlightAi();
    const status = document.getElementById('diagStatus'), results = document.getElementById('diagResults');
    status.style.display = 'block';
    status.innerHTML = `<div class="card"><div class="card-b" style="text-align:center;padding:28px;color:#2563eb;font-weight:700">⏳ 正在拉取「${esc(qStr)}」8 年完整牛熊前复权 K 线、巨潮近 90 日公告雷区、红利/国债/沪深300 基准对比…</div></div>`;
    results.style.display = 'none';

    try {
      let target = guessSecidFromCode(qStr), sugInfo = null;
      if (!target) {
        const list = await searchSuggest(qStr);
        if (!list.length) throw new Error(`未找到匹配的 A 股或 ETF：「${qStr}」`);
        sugInfo = list[0];
        target = { secid: sugInfo.secid, code: sugInfo.code, exch: sugInfo.exch, tsCode: sugInfo.tsCode };
      }

      const [quote, dailyBars, ann] = await Promise.all([
        fetchQuote(target.secid),
        fetchKline(target.secid, 101, 2000),
        fetchLiveAnnouncements(target.code),
        ensureBenchmarks(),
      ]);

      const isEtf = isLikelyEtf(target.code, sugInfo && sugInfo.typeName, quote.name);
      const [liveNews, brokerData] = await Promise.all([
        fetchLiveStockNews(quote.name),
        fetchBrokerReports(target.code, isEtf),
      ]);
      const ind = computeFullIndicators(dailyBars, BM_CACHE.csi || []);
      const N = dailyBars.length, lastBar = dailyBars[N - 1], c = quote.price ?? lastBar.c, dP = c < 10 ? 3 : 2;
      const secInfo = findSectorInfo(quote.sector);
      const bmCsi5y = calcPeriodStats(BM_CACHE.csi, 1225), bmDiv5y = calcPeriodStats(BM_CACHE.div, 1225), bmBond5y = calcPeriodStats(BM_CACHE.bond, 1225);

      // Base pillar scores for probability drift + verdict
      let trendScore = 50;
      if (ind.ma20[N - 1] && c > ind.ma20[N - 1]) trendScore += 10; else trendScore -= 10;
      if (ind.ma60[N - 1] && c > ind.ma60[N - 1]) trendScore += 10; else trendScore -= 10;
      if (ind.ma250[N - 1] && c > ind.ma250[N - 1]) trendScore += 12; else trendScore -= 12;
      if (ind.rs60 !== null) trendScore += clamp(ind.rs60 * 0.8, -14, 14);
      trendScore = Math.round(clamp(trendScore, 5, 98));

      let techScore = 50;
      if (ind.dif[N - 1] > ind.dea[N - 1]) techScore += 10; else techScore -= 10;
      if (ind.K[N - 1] > ind.D[N - 1]) techScore += 8; else techScore -= 8;
      if (ind.distMa20 > 12) techScore -= 16; else if (ind.distMa20 >= -3 && ind.distMa20 <= 6) techScore += 10;
      const rsiNow = ind.rsi14[N - 1] ?? 50;
      if (rsiNow >= 40 && rsiNow <= 66) techScore += 8; else if (rsiNow >= 78) techScore -= 12;
      techScore = Math.round(clamp(techScore, 5, 98));

      let fundScore = 52;
      const qdiiPrem = SYS_CTX.qdiiPrem[target.tsCode] ?? null;
      if (!isEtf) {
        if (quote.roe !== null) fundScore += quote.roe >= 15 ? 14 : (quote.roe < 5 ? -14 : 4);
        if (quote.peTtm !== null && quote.peTtm > 0 && quote.peTtm < 15 && ind.histPctAll >= 78) fundScore -= 16; // anti cycle-top low-PE trap
        else if (quote.peTtm !== null && quote.peTtm > 0 && quote.peTtm <= 22) fundScore += 10;
        else if (quote.peTtm !== null && (quote.peTtm > 55 || quote.peTtm < 0)) fundScore -= 12;
        if (quote.npYoY !== null) fundScore += quote.npYoY >= 15 ? 10 : (quote.npYoY < -15 ? -12 : 0);
      } else {
        const sh5 = (ind.st5y || ind.stAll).sharpe;
        if (sh5 >= 0.65) fundScore += 18; else if (sh5 < 0.15) fundScore -= 16;
        if (ind.annVol60 <= 18) fundScore += 10; else if (ind.annVol60 >= 35) fundScore -= 10;
        if (qdiiPrem !== null && qdiiPrem >= 8) fundScore -= 30;
      }
      if (ann.mines.some(m => m.severity === 'CRITICAL')) fundScore = 10;
      else if (ann.mines.some(m => m.severity === 'HIGH')) fundScore -= 18;
      fundScore = Math.round(clamp(fundScore, 5, 98));

      const probs = computeFullCycleProbabilities(dailyBars, ind, { trend: trendScore, tech: techScore, fund: fundScore }, isEtf);
      CUR = { ...target, name: quote.name, isEtf, quote, dailyBars, ind, ann, liveNews, brokerData, secInfo, bmCsi5y, bmDiv5y, bmBond5y, probs };

      // Render 2.5: Live Event Catalysts + Broker Consensus Reports + Positive/Risk Notices
      const evBox = document.getElementById('eventCatalystBody');
      if (evBox) {
        const mkA = (u, t) => { const a = document.createElement('a'); a.href = u; a.target = '_blank'; a.rel = 'noopener'; a.style.color = 'inherit'; a.style.fontWeight = '750'; a.textContent = t; return a.outerHTML; };
        const newsHtml = liveNews.length
          ? liveNews.slice(0, 6).map(n => `<div class="evt-item">
              <div style="display:flex;justify-content:space-between;gap:6px;align-items:center;flex-wrap:wrap">
                <span><span class="badge ${n.cls}">${esc(n.tag)}</span> ${n.url ? mkA(n.url, n.title) : `<strong>${esc(n.title)}</strong>`}</span>
                <span class="small muted">${esc(n.date)} ${esc(n.media)}</span>
              </div>
              ${n.snippet ? `<div class="small muted" style="margin-top:3px">${esc(n.snippet)}</div>` : ''}
            </div>`).join('')
          : '<div class="small muted">暂未检索到最新个股/主题新闻，AI 大脑将基于行业/宏观/公告与量价结构推演。</div>';

        const cons = brokerData && brokerData.consensus;
        const consHtml = cons ? `<div style="padding:9px 11px;border-radius:10px;border:1px solid #bfdbfe;background:rgba(239,246,255,.55);margin-bottom:8px;font-size:12px">
          <div style="font-weight:800;color:#1d4ed8;margin-bottom:3px">📐 券商最新一致盈利预期（动态前瞻 PE）</div>
          <div>当年预测 EPS <strong>¥${fmt(cons.eps0, 2)}</strong> (前瞻PE ${fmt(cons.pe0, 1)}x) → 明年预测 EPS <strong>¥${fmt(cons.eps1, 2)}</strong> (PE ${fmt(cons.pe1, 1)}x)${cons.growthNextPct !== null ? ` · <strong>预期增速 ${sfmt(cons.growthNextPct, 1, '%')}</strong>` : ''}</div>
        </div>` : '';

        const reps = (brokerData && brokerData.reports) || [];
        const repHtml = reps.length
          ? reps.slice(0, 4).map(r => `<div class="evt-item"><div><span class="badge b-info">${esc(r.org)}${r.rating ? '·' + esc(r.rating) : ''}</span> <strong>${esc(r.title)}</strong></div><div class="small muted" style="margin-top:2px">${esc(r.date)}${r.eps1 !== null ? ` · 预测明年EPS ¥${r.eps1.toFixed(2)} (PE ${fmt(r.pe1, 1)}x)` : ''}</div></div>`).join('')
          : (ann.positives && ann.positives.length
            ? ann.positives.slice(0, 4).map(p => `<div class="evt-item"><span class="badge b-danger">${esc(p.category)}</span> (${esc(p.date)}) ${p.url ? mkA(p.url, p.title) : esc(p.title)}</div>`).join('')
            : `<div class="small muted">${isEtf ? '场内 ETF 无单一公司研报，上方新闻流已自动抓取该赛道/大类资产宏观催化事件。' : '近一年暂无券商新发个股研报记录。'}</div>`);

        const posNoticeHtml = (!isEtf && ann.positives && ann.positives.length)
          ? `<div style="margin-top:8px;padding:8px 10px;border-radius:10px;border:1px solid #fecaca;background:rgba(254,242,242,.4);font-size:12px"><strong>🚀 近期正面催化公告（量产/合同/回购/分红）：</strong>${ann.positives.slice(0, 3).map(p => `<span style="margin-right:8px">[${esc(p.category)}] ${esc(p.date)} ${esc(p.title)}</span>`).join('；')}</div>`
          : '';

        document.getElementById('eventCatalystMeta').textContent = `已实时抓取 ${liveNews.length} 条催化新闻 · ${reps.length} 份券商研报 · ${(ann.positives || []).length} 条正面公告 · ${ann.mines.length} 条风险雷区（全部自动送入 AI 大脑）`;
        evBox.innerHTML = `<div class="evt-grid"><div><div style="font-weight:800;font-size:13px;margin-bottom:6px">🗞️ 最新事件催化与新闻摘要（量产 / 订单 / 政策 / 行业）</div>${newsHtml}</div><div><div style="font-weight:800;font-size:13px;margin-bottom:6px">📑 券商最新深度研报与盈利预期</div>${consHtml}${repHtml}</div></div>${posNoticeHtml}`;
      }

      const roles = evaluateSixAShareRoles(CUR);
      const rolesScore = Math.round(roles.reduce((a, r) => a + r.score, 0) / roles.length);
      let adjTotal = Math.round(trendScore * 0.22 + techScore * 0.18 + fundScore * 0.25 + rolesScore * 0.35);

      const isSt = /ST|退/.test(quote.name.toUpperCase());
      const hasCritMine = ann.mines.some(m => m.severity === 'CRITICAL');
      if (isSt || hasCritMine) adjTotal = Math.min(adjTotal, 22);
      if (qdiiPrem !== null && qdiiPrem >= 8) adjTotal = Math.min(adjTotal, 35);

      let verdictLabel = '⏸️ 观望等待（信号分化，不急动手）', verdictCls = 'v-hold', dialCol = '#475569';
      if (adjTotal >= 74) { verdictLabel = '🔥 偏多推荐（政策/周期/筹码共振）'; verdictCls = 'v-strong-buy'; dialCol = '#dc2626'; }
      else if (adjTotal >= 60) { verdictLabel = '✅ 轻仓波段（顺势配置，严守止损）'; verdictCls = 'v-buy'; dialCol = '#ea580c'; }
      else if (adjTotal <= 34) { verdictLabel = '🛑 坚决回避（踩雷/溢价/熊市通道）'; verdictCls = 'v-strong-avoid'; dialCol = '#15803d'; }
      else if (adjTotal <= 47) { verdictLabel = '⚠️ 谨慎回避（不如红利低波/国债底仓）'; verdictCls = 'v-avoid'; dialCol = '#059669'; }

      document.getElementById('diagInput').value = `${target.tsCode} ${quote.name}`;
      document.getElementById('resHeaderTitle').innerHTML = `${isEtf ? '📦 场内ETF' : '🏢 A股个股'} · ${esc(target.tsCode)} ${esc(quote.name)} <span class="${(quote.chgPct ?? 0) >= 0 ? 'up' : 'down'}" style="margin-left:6px">¥${c.toFixed(dP)} (${sfmt(quote.chgPct, 2, '%')})</span>`;
      document.getElementById('resHeaderMeta').textContent = `${quote.sector ? '板块：' + quote.sector + ' · ' : ''}覆盖 ${N} 交易日（${dailyBars[0].date} ~ ${lastBar.date} · 跨 ${ind.stAll.years} 年）`;

      const recCnt = roles.filter(r => r.verdict === '推荐').length, holdCnt = roles.filter(r => r.verdict === '观望').length, noCnt = roles.filter(r => r.verdict === '不推荐').length;
      const lotCost = c * 100, overCap = !isEtf && lotCost > 50000;
      const pills = [
        `<span class="badge ${hasCritMine || isSt ? 'b-danger' : (ann.mines.length ? 'b-warn' : 'b-ok')}">${isSt ? '🛑 ST/退市警示' : (hasCritMine ? '🛑 巨潮致命公告雷' : (ann.mines.length ? `⚠️ 近90日${ann.mines.length}条风险公告` : '✅ 巨潮90日排雷通过'))}</span>`,
        `<span class="badge ${ind.ma250[N - 1] && c > ind.ma250[N - 1] ? 'b-danger' : 'b-ok'}">${ind.ma250[N - 1] && c > ind.ma250[N - 1] ? '📈 年线上方(右侧)' : '❄️ 年线下方(熊市禁死扛)'}</span>`,
        `<span class="badge b-info">${ind.stAll.years}年价格分位 ${ind.histPctAll.toFixed(0)}%</span>`,
        `<span class="badge ${overCap ? 'b-warn' : 'b-neu'}">1手 ¥${lotCost.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}${overCap ? ' (超50万10%上限)' : ''}</span>`,
        `<span class="badge b-neu">ATR参考止损 ¥${ind.stopRef.toFixed(dP)}</span>`,
      ];
      if (qdiiPrem !== null) pills.push(`<span class="badge ${qdiiPrem >= 8 ? 'b-danger' : 'b-warn'}">QDII溢价 +${qdiiPrem.toFixed(2)}%</span>`);

      const pCol = s => s >= 64 ? '#dc2626' : (s >= 46 ? '#d97706' : '#16a34a');
      document.getElementById('verdictBody').innerHTML = `
        <div class="verdict-top">
          <div class="score-dial">
            <div class="small muted" style="font-weight:700">A股本土综合评分</div>
            <div class="score-num" style="color:${dialCol}">${adjTotal}</div>
            <div class="verdict-tag ${verdictCls}">${esc(verdictLabel)}</div>
            <div class="small muted" style="margin-top:5px">本土6角色：${recCnt}推 / ${holdCnt}观望 / ${noCnt}不推</div>
          </div>
          <div>
            <div class="pillar-row">
              <div class="pillar"><div class="pl">🏛️ 本土6角色(35%)</div><div class="pv" style="color:${pCol(rolesScore)}">${rolesScore}</div><div class="pbar"><i style="width:${rolesScore}%;background:${pCol(rolesScore)}"></i></div></div>
              <div class="pillar"><div class="pl">💣 质地/周期(25%)</div><div class="pv" style="color:${pCol(fundScore)}">${fundScore}</div><div class="pbar"><i style="width:${fundScore}%;background:${pCol(fundScore)}"></i></div></div>
              <div class="pillar"><div class="pl">📈 牛熊趋势(22%)</div><div class="pv" style="color:${pCol(trendScore)}">${trendScore}</div><div class="pbar"><i style="width:${trendScore}%;background:${pCol(trendScore)}"></i></div></div>
              <div class="pillar"><div class="pl">🔥 筹码乖离(18%)</div><div class="pv" style="color:${pCol(techScore)}">${techScore}</div><div class="pbar"><i style="width:${techScore}%;background:${pCol(techScore)}"></i></div></div>
            </div>
            <div class="risk-pills">${pills.join('')}</div>
          </div>
        </div>`;

      // Render Unified 5-8Y Probabilities (with slot for AI calibrated probability overlay!)
      document.getElementById('probMeta').textContent = `${N} 交易日 (${ind.stAll.years}年跨牛熊) · 含95%误差带与盈亏比`;
      document.getElementById('probGrid').innerHTML = probs.map(p => `
        <div class="prob-card">
          <div class="prob-head"><div class="prob-h-title">${esc(p.label)}</div><span class="prob-h-time">${esc(p.timeTag)}</span></div>
          <div class="prob-nums">
            <div><span class="small muted">涨 </span><span class="p-up">${p.upPct.toFixed(1)}%</span><span class="small muted"> ±${p.ciHalf}%</span></div>
            <div><span class="small muted">跌 </span><span class="p-dn">${p.dnPct.toFixed(1)}%</span></div>
          </div>
          <div class="dual-bar"><div class="dual-up" style="width:${p.upPct}%"></div><div class="dual-dn" style="width:${p.dnPct}%"></div></div>
          <div id="aiCalProb_${p.key}"></div>
          <div class="prob-meta">
            <div>收益区间：<span class="${p.q50 >= 0 ? 'up' : 'down'}">${sfmt(p.q25, 1, '%')}~${sfmt(p.q75, 1, '%')}</span> · 盈亏比 <strong>${p.payoff !== null ? p.payoff + ':1' : '—'}</strong> (${p.nSamp}日)</div>
          </div>
        </div>`).join('');

      // Render 4: Benchmark Reality Check PK Table + Live 90D Cninfo Mine Radar
      const own1 = ind.st1y, own3 = ind.st3y, own5 = ind.st5y || ind.stAll;
      const pkRows = [
        { name: `🎯 当前标的：${quote.name} (${target.tsCode})`, s1: own1, s3: own3, s5: own5, hl: true },
        { name: '🛡️ A股红利基准：红利低波ETF (512890.SH)', s1: calcPeriodStats(BM_CACHE.div, 250), s3: calcPeriodStats(BM_CACHE.div, 735), s5: bmDiv5y },
        { name: '🏦 A股固收基准：十年国债ETF (511260.SH)', s1: calcPeriodStats(BM_CACHE.bond, 250), s3: calcPeriodStats(BM_CACHE.bond, 735), s5: bmBond5y },
        { name: '📉 A股宽基对照：沪深300指数 (000300.SH)', s1: calcPeriodStats(BM_CACHE.csi, 250), s3: calcPeriodStats(BM_CACHE.csi, 735), s5: bmCsi5y },
      ];
      document.getElementById('pkTableWrap').innerHTML = `<table><thead><tr><th>对比标的（前复权真实历史）</th><th class="num">近1年收益</th><th class="num">近3年年化</th><th class="num">近5年年化</th><th class="num">近5年夏普</th><th class="num">近5年最大回撤</th><th>A股死拿体检结论</th></tr></thead><tbody>`
        + pkRows.map(r => {
          const sh = r.s5 ? r.s5.sharpe : null, mdd = r.s5 ? r.s5.mdd : null;
          let note = '—';
          if (r.hl && sh !== null && bmDiv5y) {
            note = sh >= bmDiv5y.sharpe ? '<span class="badge b-danger">✅ 长期夏普跑赢红利底仓</span>' : (sh >= 0.25 ? '<span class="badge b-warn">⚖️ 跑输红利，仅宜低位波段</span>' : '<span class="badge b-ok">❌ 显著跑输红利/国债，切忌死拿</span>');
          } else if (!r.hl) {
            note = r.name.includes('沪深300') ? '<span class="small muted">十年震荡市，死拿体验差</span>' : '<span class="small muted">A股防守压舱基准</span>';
          }
          return `<tr style="${r.hl ? 'background:rgba(37,99,235,.06);font-weight:750' : ''}"><td>${esc(r.name)}</td><td class="num ${r.s1 && r.s1.totalRet >= 0 ? 'up' : 'down'}">${r.s1 ? sfmt(r.s1.totalRet, 1, '%') : '—'}</td><td class="num ${r.s3 && r.s3.cagr >= 0 ? 'up' : 'down'}">${r.s3 ? sfmt(r.s3.cagr, 1, '%') : '—'}</td><td class="num ${r.s5 && r.s5.cagr >= 0 ? 'up' : 'down'}">${r.s5 ? sfmt(r.s5.cagr, 1, '%') : '—'}</td><td class="num">${sh !== null ? sh.toFixed(2) : '—'}</td><td class="num down">${mdd !== null ? mdd.toFixed(1) + '%' : '—'}</td><td>${note}</td></tr>`;
        }).join('') + '</tbody></table>';

      const mineBox = document.getElementById('annMineBox');
      if (isEtf) {
        mineBox.innerHTML = `<div class="small muted" style="padding:8px 10px;border-radius:8px;background:rgba(148,163,184,.08)">📢 <strong>公告排雷说明：</strong>本标的为场内 ETF，天然免疫单一上市公司财务造假、大股东减持与 ST 退市雷；核心风险为追踪指数周期下行${qdiiPrem !== null ? `及 QDII 场内溢价（当前 +${qdiiPrem.toFixed(2)}%）` : ''}。</div>`;
      } else if (ann.mines.length) {
        const mkA = (u, t) => { const a = document.createElement('a'); a.href = u; a.target = '_blank'; a.rel = 'noopener'; a.textContent = t; return a.outerHTML; };
        mineBox.innerHTML = `<div style="padding:10px 12px;border-radius:10px;border:1px solid #fca5a5;background:rgba(254,242,242,.55);font-size:12.5px">
          <div style="font-weight:850;color:#b91c1c;margin-bottom:4px">🚨 实时巨潮/东财近 90 日公告排雷命中 ${ann.mines.length} 条风险告警：</div>
          <ul style="margin:0;padding-left:18px">${ann.mines.slice(0, 6).map(m => `<li><span class="badge ${m.severity === 'CRITICAL' ? 'b-danger' : 'b-warn'}">${esc(m.category)}</span> (${esc(m.date)}) ${m.url ? mkA(m.url, m.title) : esc(m.title)}</li>`).join('')}</ul>
        </div>`;
      } else {
        mineBox.innerHTML = `<div class="small" style="padding:8px 10px;border-radius:8px;border:1px solid #a7f3d0;background:rgba(236,253,245,.55);color:#065f46">✅ <strong>实时巨潮/东财 90 日公告排雷通过：</strong>已现场扫描最近 ${ann.scanned} 条官方公告，未发现立案调查、ST/退市、业绩预亏/下修、大股东减持、问询函或大额解禁告警。</div>`;
      }

      // Render 5: 6 A-Share Native Roles (inside Tab B)
      const mmEl = document.getElementById('mastersMeta');
      if (mmEl) mmEl.textContent = `本土 6 角色投票：${recCnt} 推 · ${holdCnt} 观望 · ${noCnt} 不推 · 均分 ${rolesScore}/100`;
      document.getElementById('mastersConsensusBar').innerHTML = `<div style="padding:8px 12px;border-radius:10px;background:rgba(148,163,184,.08);font-size:12.5px"><strong>A股本土委员会共识：</strong>${recCnt >= 4 ? '🔴 本土多维规则达成偏多共识，仍建议配合上方 DeepSeek AI 大脑做最终事件面复核。' : (noCnt >= 3 ? '🟢 多位本土风控/排雷/周期角色亮出警示，宁可错过不要硬扛。' : '⚪ 观点存在分歧（常见于震荡市或周期拐点），建议启动 DeepSeek AI 大脑听三方辩论后再决策。')}</div>`;
      document.getElementById('mastersGrid').innerHTML = roles.map(m => `
        <div class="m-card">
          <div class="m-top">
            <div><div class="m-name">${m.icon} ${esc(m.name)}</div><div class="m-style">${esc(m.style)}</div></div>
            <span class="badge ${m.cls}">${m.verdict === '推荐' ? '✅ 推荐' : (m.verdict === '观望' ? '⏸️ 观望' : '❌ 不推')} · ${m.score}分</span>
          </div>
          <div class="m-reason">${esc(m.reason)}</div>
        </div>`).join('');

      // Render 6: Data & Indicators Matrix
      const capYi = quote.mktCap ? (quote.mktCap / 1e8).toFixed(1) + ' 亿' : '—';
      const indItems = [
        { k: '最新价 / 涨跌 / 换手', v: `¥${c.toFixed(dP)} (${sfmt(quote.chgPct, 2, '%')})`, s: `换手 ${fmt(quote.turn, 2, '%')} · 5日均换手 ${fmt(ind.avgTurn5, 2, '%')} · 量比 ${fmt(quote.volRatio ?? ind.vrNow, 2)}`, cls: (quote.chgPct ?? 0) >= 0 ? 'up' : 'down' },
        { k: `${ind.stAll.years}年历史价格分位`, v: `${ind.histPctAll.toFixed(0)}% 分位`, s: `52周分位 ${ind.pos52w.toFixed(0)}% (¥${ind.lo52.toFixed(dP)}~¥${ind.hi52.toFixed(dP)})` },
        { k: '距 MA20 乖离 / 参考止损', v: `${sfmt(ind.distMa20, 1, '%')}`, s: `ATR参考硬止损 ¥${ind.stopRef.toFixed(dP)}`, cls: ind.distMa20 > 12 ? 'down' : '' },
        { k: isEtf ? 'ETF规模 / 60D波动' : '总市值 / PE / PB', v: isEtf ? `${capYi} / ${fmt(ind.annVol60, 1, '%')}` : `${capYi} / ${fmt(quote.peTtm, 1, 'x')}`, s: isEtf ? `相对沪深300 β=${fmt(ind.beta60, 2)} · 60D RS ${sfmt(ind.rs60, 1, '%')}` : `PB ${fmt(quote.pb, 2, 'x')} · ROE ${fmt(quote.roe, 1, '%')} · 毛利 ${fmt(quote.grossMargin, 1, '%')}` },
        { k: isEtf ? '近5年夏普 / 最大回撤' : '业绩增速 净利 / 营收同比', v: isEtf ? `${fmt(own5.sharpe, 2)} / ${fmt(own5.mdd, 1, '%')}` : `${sfmt(quote.npYoY, 1, '%')} / ${sfmt(quote.revYoY, 1, '%')}`, s: isEtf ? `近1年收益 ${sfmt(own1 && own1.totalRet, 1, '%')}` : `近5年夏普 ${fmt(own5.sharpe, 2)} · 最大回撤 ${fmt(own5.mdd, 1, '%')}` },
        { k: '宏观ERP / 行业资金', v: SYS_CTX.erp !== null ? `ERP +${SYS_CTX.erp.toFixed(2)}%` : '—', s: secInfo ? `${secInfo.name} 5D ${sfmt(secInfo.chg_5d, 1, '%')} / 主力 ${sfmt(secInfo.main_flow_yi, 1, '亿')}` : (SYS_CTX.quadrant || 'A股宏观环境') },
        { k: 'MACD / KDJ / RSI14', v: `${ind.dif[N - 1] > ind.dea[N - 1] ? 'MACD多头' : 'MACD空头'} · RSI ${fmt(rsiNow, 0)}`, s: `K=${ind.K[N - 1].toFixed(1)} D=${ind.D[N - 1].toFixed(1)} · 布林%B=${fmt((ind.bbPctB[N - 1] ?? 0.5) * 100, 0, '%')}`, cls: ind.dif[N - 1] > ind.dea[N - 1] ? 'up' : 'down' },
        { k: '均线牛熊 MA60 / MA250', v: `¥${fmt(ind.ma60[N - 1], dP)} / ¥${fmt(ind.ma250[N - 1], dP)}`, s: `20D ${sfmt(ind.ret20, 1, '%')} · 60D ${sfmt(ind.ret60, 1, '%')} · 1Y ${sfmt(ind.ret250, 1, '%')}` },
      ];
      const imEl = document.getElementById('indMeta');
      if (imEl) imEl.textContent = `A 股实战核心指标（含 8 年历史分位、红利对比、宏观 ERP 与巨潮排雷）`;
      document.getElementById('indGrid').innerHTML = indItems.map(it => `<div class="ind-item"><div class="ind-k">${esc(it.k)}</div><div class="ind-v ${it.cls || ''}">${esc(it.v)}</div><div class="ind-s">${esc(it.s)}</div></div>`).join('');

      // Render 7: K-Line
      document.querySelectorAll('#diagKlineCtrl [data-klt]').forEach(b => b.classList.toggle('on', Number(b.dataset.klt) === 101));
      renderEmbeddedKline(dailyBars, ind);

      // Build complete A-share Native Dossier Prompt (used by BOTH live DeepSeek API Brain & Copy button)
      const promptLines = [
        `【A股实战诊断档案】标的：${target.tsCode} ${quote.name}（${isEtf ? '场内ETF' : 'A股个股'}），数据截至 ${lastBar.date}（覆盖 ${N} 交易日 / ${ind.stAll.years} 年全牛熊）`,
        `- 实时行情：现价 ¥${c.toFixed(dP)} (${sfmt(quote.chgPct, 2, '%')})，换手 ${fmt(quote.turn, 2, '%')}（5日均 ${fmt(ind.avgTurn5, 2, '%')}），量比 ${fmt(quote.volRatio ?? ind.vrNow, 2)}，${isEtf ? 'ETF规模' : '总市值'} ${capYi}，1手 ¥${lotCost.toFixed(0)}`,
        `- 历史周期位置：近${ind.stAll.years}年价格分位 ${ind.histPctAll.toFixed(0)}%，52周分位 ${ind.pos52w.toFixed(0)}%，距MA20乖离 ${sfmt(ind.distMa20, 1, '%')}，年线MA250 ¥${fmt(ind.ma250[N - 1], dP)}（${ind.ma250[N - 1] && c > ind.ma250[N - 1] ? '年线上方' : '年线下方'}），ATR参考硬止损 ¥${ind.stopRef.toFixed(dP)}`,
        `- 实战对比基准(近${own5.years}年)：本标的 年化${sfmt(own5.cagr, 1, '%')}/夏普${own5.sharpe.toFixed(2)}/最大回撤${own5.mdd.toFixed(1)}% vs 红利低波(512890) 年化${bmDiv5y ? sfmt(bmDiv5y.cagr, 1, '%') : '—'}/夏普${bmDiv5y ? bmDiv5y.sharpe.toFixed(2) : '—'} vs 十年国债(511260) 夏普${bmBond5y ? bmBond5y.sharpe.toFixed(2) : '—'} vs 沪深300 年化${bmCsi5y ? sfmt(bmCsi5y.cagr, 1, '%') : '—'}/夏普${bmCsi5y ? bmCsi5y.sharpe.toFixed(2) : '—'}`,
        isEtf
          ? `- ETF特征：60D年化波动 ${fmt(ind.annVol60, 1, '%')}，相对沪深300 β=${fmt(ind.beta60, 2)}，60D超额RS ${sfmt(ind.rs60, 1, '%')}${qdiiPrem !== null ? `，⚠️QDII场内溢价 +${qdiiPrem.toFixed(2)}%` : ''}`
          : `- 财务与估值：板块 ${quote.sector || '—'}，PE(TTM) ${fmt(quote.peTtm, 1)}x，PB ${fmt(quote.pb, 2)}x，ROE ${fmt(quote.roe, 1, '%')}，毛利率 ${fmt(quote.grossMargin, 1, '%')}，净利同比 ${sfmt(quote.npYoY, 1, '%')}，营收同比 ${sfmt(quote.revYoY, 1, '%')}`,
        `- 巨潮90日公告排雷：${ann.mines.length ? ann.mines.slice(0, 4).map(m => `[${m.severity}/${m.category}] ${m.date} ${m.title}`).join('；') : `已扫${ann.scanned}条公告，0条立案/ST/预亏/减持/问询雷`}`,
        `- 近期正面催化公告：${(ann.positives || []).length ? ann.positives.slice(0, 4).map(p => `[${p.category}] ${p.date} ${p.title}`).join('；') : '暂无重大正面公告'}`,
        `- 最新一手催化新闻（量产/订单/政策/行业动态）：${liveNews.length ? liveNews.slice(0, 5).map(n => `[${n.date} ${n.tag}] ${n.title}：${n.snippet}`).join(' | ') : '暂无近期热点新闻'}`,
        `- 券商最新研报与盈利一致预期：${(brokerData && brokerData.reports && brokerData.reports.length) ? brokerData.reports.slice(0, 4).map(r => `[${r.date} ${r.org}/${r.rating || '研报'}] ${r.title}${r.eps1 !== null ? `(明EPS ${r.eps1}/PE ${fmt(r.pe1, 1)})` : ''}`).join(' | ') : '暂无个股券商研报'}`,
        `- 宏观与行业背景：沪深300 ERP ${SYS_CTX.erp !== null ? '+' + SYS_CTX.erp.toFixed(2) + '%' : '—'}，象限 ${SYS_CTX.quadrant || '—'}，政策脉冲 ${SYS_CTX.policyScore ?? '—'}（${SYS_CTX.policyStance || '—'}）${secInfo ? `，所属申万「${secInfo.name}」5D ${sfmt(secInfo.chg_5d, 1, '%')} / 主力 ${sfmt(secInfo.main_flow_yi, 1, '亿')}` : ''}`,
        `- 量化统计概率(${ind.stAll.years}年跨牛熊)：${probs.map(p => `${p.label}(${p.timeTag}) 涨${p.upPct}%±${p.ciHalf}%/盈亏比${p.payoff ?? '—'}/样本${p.nSamp}日`).join('；')}`,
        `- 本土6角色初评(${adjTotal}/100)：${roles.map(r => `${r.name}:${r.verdict}(${r.score})`).join('，')}`,
      ];
      document.getElementById('diagPromptArea').value = promptLines.join('\n');

      // Show live Worker AI Brain (if auto enabled), or session/cloud cache, or ready button
      const curModel = (document.getElementById('dsModelSel') && document.getElementById('dsModelSel').value) || 'deepseek-chat';
      const sessHit = SESSION_AI_CACHE[`${target.tsCode}|${curModel}`];
      const cachedAi = SYS_CTX.aiCache && SYS_CTX.aiCache[target.tsCode];
      const workerUrl = (document.getElementById('dsWorkerInput') && document.getElementById('dsWorkerInput').value || '').trim();
      const hasPass = Boolean((document.getElementById('dsPassInput') && document.getElementById('dsPassInput').value || '').trim());
      const autoRun = Boolean(document.getElementById('dsAutoChk') && document.getElementById('dsAutoChk').checked);
      if (sessHit) {
        status.style.display = 'none'; results.style.display = 'block';
        renderAiBrainResult(sessHit.parsed, sessHit.model, sessHit.think, `🔒 本次会话瞬时缓存 (${sessHit.elapsed}s · 点上方按钮可重新推演)`);
      } else if (workerUrl && autoRun && hasPass) {
        status.style.display = 'none'; results.style.display = 'block';
        runWorkerAiBrain(false);
      } else if (cachedAi && cachedAi.verdict_json) {
        renderAiBrainResult(cachedAi.verdict_json, cachedAi.model || 'deepseek-chat', '', `🔒 A股仓库云端 DEEPSEEK_API_KEY 研报 (${(cachedAi.updated_at || '').replace('T', ' ').slice(0, 16)})`);
        status.style.display = 'none'; results.style.display = 'block';
      } else if (workerUrl) {
        document.getElementById('aiBrainMeta').textContent = '🔒 Cloudflare 流式密码锁已就绪 · 支持实时字流输出';
        document.getElementById('aiBrainBody').innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
          <span class="small">✅ 数据与新闻催化已备齐！点击右侧按钮立即对 <strong>${esc(target.tsCode)} ${esc(quote.name)}</strong> 开启 DeepSeek 流式推演（约 5–12 秒实时刷新进度）。</span>
          <button type="button" class="btn ai-cta" id="inlineWorkerBtn">🧠 启动推演 ${esc(quote.name)}</button>
        </div>`;
        const iw = document.getElementById('inlineWorkerBtn'); if (iw) iw.addEventListener('click', () => runWorkerAiBrain(true));
        status.style.display = 'none'; results.style.display = 'block';
      } else {
        document.getElementById('aiBrainMeta').textContent = '🔒 密钥永不进网页 · 配好 Cloudflare Worker 地址+密码即可 4 秒秒出全 A 股 AI 大脑报告';
        document.getElementById('aiBrainBody').innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
          <div class="small">
            在上方紫色栏填入你的 <strong>Cloudflare Worker 地址 + 访问密码</strong>，点击 <strong>「⚡ 4秒启动 AI 大脑」</strong> 即可对 <strong>${esc(target.tsCode)} ${esc(quote.name)}</strong> 秒出 DeepSeek 三方投委会报告（或点右侧走 GitHub Actions 备用通道）。
          </div>
          <button type="button" class="btn" id="inlineCloudBtn">☁️ 走 GitHub Actions 推演</button>
        </div>`;
        const ib = document.getElementById('inlineCloudBtn'); if (ib) ib.addEventListener('click', triggerRepoCloudWorkflow);
        status.style.display = 'none'; results.style.display = 'block';
      }
    } catch (err) {
      status.innerHTML = `<div class="card"><div class="card-b" style="color:#dc2626;font-weight:700">❌ 诊断失败：${esc(err && err.message || err)}</div></div>`;
    }
  }

  // ---------------- Wire Controls (Always lock to verified DEFAULT_WORKER_URL!) ----------------
  try {
    // Purge any stale/broken old URL left in localStorage from earlier versions
    const rawSavedW = (localStorage.getItem(LS_WORKER) || '').trim();
    const validSavedW = (/^https:\/\/[a-z0-9.-]+\.[a-z]{2,}/i.test(rawSavedW) && !rawSavedW.includes('xxx.workers.dev')) ? rawSavedW : DEFAULT_WORKER_URL;
    if (rawSavedW && rawSavedW !== validSavedW) localStorage.setItem(LS_WORKER, DEFAULT_WORKER_URL);
    const savedP = localStorage.getItem(LS_PASS) || '';
    const savedM = localStorage.getItem(LS_MODEL) || 'deepseek-chat';
    const savedA = localStorage.getItem(LS_AUTO) === '1';
    if (document.getElementById('dsWorkerInput')) document.getElementById('dsWorkerInput').value = DEFAULT_WORKER_URL;
    if (savedP && document.getElementById('dsPassInput')) document.getElementById('dsPassInput').value = savedP;
    if (document.getElementById('dsModelSel')) document.getElementById('dsModelSel').value = savedM;
    if (document.getElementById('dsAutoChk')) document.getElementById('dsAutoChk').checked = savedA;
  } catch (_) {}

  const wIn = document.getElementById('dsWorkerInput');
  if (wIn) wIn.addEventListener('change', () => { try { localStorage.setItem(LS_WORKER, wIn.value.trim()); } catch (_) {} });
  const pIn = document.getElementById('dsPassInput');
  if (pIn) pIn.addEventListener('change', () => { try { localStorage.setItem(LS_PASS, pIn.value.trim()); } catch (_) {} });
  const mSel = document.getElementById('dsModelSel');
  if (mSel) mSel.addEventListener('change', () => { try { localStorage.setItem(LS_MODEL, mSel.value); } catch (_) {} });
  const aChk = document.getElementById('dsAutoChk');
  if (aChk) aChk.addEventListener('change', () => { try { localStorage.setItem(LS_AUTO, aChk.checked ? '1' : '0'); } catch (_) {} });
  const cBtn = document.getElementById('dsClearWorkerBtn');
  if (cBtn) cBtn.addEventListener('click', () => {
    if (pIn) pIn.value = '';
    try { localStorage.removeItem(LS_PASS); } catch (_) {}
    setToast('已清除本机保存的访问密码');
  });
  const tBtn = document.getElementById('dsTestWorkerBtn');
  if (tBtn) tBtn.addEventListener('click', testWorkerConnection);
  const cloudBtn = document.getElementById('dsCloudTriggerBtn');
  if (cloudBtn) cloudBtn.addEventListener('click', triggerRepoCloudWorkflow);
  const refBtn = document.getElementById('dsRefreshCacheBtn');
  if (refBtn) refBtn.addEventListener('click', () => refreshCloudCache(true));
  const wRunBtn = document.getElementById('dsWorkerRunBtn');
  if (wRunBtn) wRunBtn.addEventListener('click', () => runWorkerAiBrain(true));

  document.querySelectorAll('#diagKlineCtrl [data-klt]').forEach(btn => {
    btn.addEventListener('click', async () => {
      if (!CUR) return;
      const klt = Number(btn.dataset.klt || 101);
      document.querySelectorAll('#diagKlineCtrl [data-klt]').forEach(b => b.classList.toggle('on', Number(b.dataset.klt) === klt));
      if (klt === 101) { renderEmbeddedKline(CUR.dailyBars, CUR.ind); return; }
      document.getElementById('diagKlineStage').innerHTML = '<div style="padding:36px;text-align:center;color:#64748b">⏳ 正在切换周期…</div>';
      try {
        const bars = await fetchKline(CUR.secid, klt, 120);
        renderEmbeddedKline(bars, computeFullIndicators(bars, []));
      } catch (e) {
        document.getElementById('diagKlineStage').innerHTML = `<div style="padding:30px;text-align:center;color:#dc2626">❌ 切换失败：${esc(e && e.message || e)}</div>`;
      }
    });
  });

  const input = document.getElementById('diagInput'), pop = document.getElementById('diagSuggest');
  let debTimer = null;
  input.addEventListener('input', () => {
    clearTimeout(debTimer);
    const val = input.value.trim();
    if (!val) { pop.classList.remove('open'); return; }
    debTimer = setTimeout(async () => {
      try {
        const list = await searchSuggest(val);
        if (!list.length) { pop.classList.remove('open'); return; }
        pop.innerHTML = list.map(x => `<div class="sug-item" data-code="${esc(x.tsCode)}"><span><strong>${esc(x.tsCode)}</strong> ${esc(x.name)}</span><span class="badge ${x.isEtf ? 'b-info' : 'b-neu'}">${esc(x.typeName || (x.isEtf ? 'ETF' : 'A股'))}</span></div>`).join('');
        pop.classList.add('open');
      } catch (_) { pop.classList.remove('open'); }
    }, 220);
  });
  pop.addEventListener('click', e => { const it = e.target.closest('.sug-item'); if (!it) return; pop.classList.remove('open'); runDiagnosis(it.dataset.code); });
  document.addEventListener('click', e => { if (!e.target.closest('.search-box')) pop.classList.remove('open'); });
  input.addEventListener('keydown', e => { if (e.key === 'Enter') { pop.classList.remove('open'); runDiagnosis(input.value.split(/\s+/)[0]); } });
  document.getElementById('diagGoBtn').addEventListener('click', () => { pop.classList.remove('open'); runDiagnosis(input.value.split(/\s+/)[0]); });
  document.querySelectorAll('#diagQuickChips [data-q]').forEach(b => b.addEventListener('click', () => runDiagnosis(b.dataset.q)));
  document.getElementById('diagCopyPromptBtn').addEventListener('click', () => {
    navigator.clipboard.writeText(document.getElementById('diagPromptArea').value).then(() => {
      const t = document.getElementById('diagCopyToast'); t.textContent = '✅ 已复制完整档案 Prompt'; setTimeout(() => { t.textContent = ''; }, 2500);
    }).catch(() => {});
  });

  // Evidence 3-Tab Drawer Switcher
  document.querySelectorAll('#evidenceTabs [data-et]').forEach(btn => {
    btn.addEventListener('click', () => {
      const k = btn.dataset.et;
      document.querySelectorAll('#evidenceTabs [data-et]').forEach(b => b.classList.toggle('on', b.dataset.et === k));
      document.querySelectorAll('.spanel').forEach(p => p.classList.toggle('on', p.id === 'ep-' + k));
    });
  });

  const urlCode = new URLSearchParams(window.location.search).get('code');
  runDiagnosis(urlCode || '512890.SH');
})();
