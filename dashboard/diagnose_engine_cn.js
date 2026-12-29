/* Universal A-Share Stock & ETF Diagnostic Engine (`diagnose_engine_cn.js`)
 *
 * Works for ANY China A-share stock or listed ETF (5,000+ stocks & 1,000+ ETFs) with ZERO API keys:
 *  - Auto-resolves 6-digit code, ts_code (e.g. 600519.SH / 512890.SH), Chinese name, or pinyin
 *  - Fetches live quote & fundamentals via EastMoney JSONP (`push2.eastmoney.com`)
 *  - Fetches 520-day 前复权 daily K-lines + CSI300 benchmark K-lines (`push2his.eastmoney.com`) with Tencent fallback
 *  - Computes full technicals (MA5/10/20/60/120/250, MACD, KDJ, RSI14, BB%B, VolRatio, Sharpe, MaxDD, RS/Beta vs CSI300)
 *  - Evaluates 6 Investment Masters (Buffett, Graham, O'Neil, Peter Lynch, Ray Dalio, Jim Simons)
 *  - Calculates Short (5D ≈ 1W) / Medium (20D ≈ 1M) / Med-Long (60D ≈ 1Q) / Long (120-250D ≈ 6M-1Y)
 *    Up/Down Probability Percentages via Empirical State-Analog Win Rate + Drift/Vol Normal CDF Bayes Shrinkage
 *  - Renders embedded 4-Pane Interactive SVG K-Line with Glowing Indicator Trigger Circles (1D / 15m / 1H / 1W)
 *  - Strictly read-only: NEVER mutates CN-500000-001 paper ledger.
 */
(function () {
  'use strict';

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = v => { const n = Number(v); return (v !== '' && v !== '-' && v !== null && v !== undefined && isFinite(n)) ? n : null; };
  const fmt = (v, d = 2, suf = '') => (v === null || v === undefined || !isFinite(v)) ? '—' : (Number(v).toFixed(d) + suf);
  const sfmt = (v, d = 2, suf = '') => (v === null || v === undefined || !isFinite(v)) ? '—' : ((Number(v) >= 0 ? '+' : '') + Number(v).toFixed(d) + suf);
  const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));

  let SEQ = 0;
  let CUR_ITEM = null; // { secid, tsCode, code, name, isEtf, quote, dailyBars, csiBars }
  let CUR_KLT = 101;
  let QDII_PREMIUMS = {};

  // Load local QDII live premium alerts if present
  fetch('./dashboard/data/ai_context_packet_cn.json?t=' + Date.now(), { cache: 'no-store' })
    .then(r => r.ok ? r.json() : null)
    .then(pkt => {
      if (!pkt) return;
      for (const x of (pkt.qdii_bubble_alerts || [])) {
        if (x && x.ticker && isFinite(Number(x.premium_pct))) {
          QDII_PREMIUMS[String(x.ticker).toUpperCase()] = Number(x.premium_pct);
        }
      }
    }).catch(() => {});

  // ---------------- JSONP Helpers ----------------
  function jsonp(url, cbParam = 'cb', timeoutMs = 7000) {
    return new Promise((resolve, reject) => {
      const cbName = '__diagCb_' + (++SEQ) + '_' + Date.now();
      const sep = url.includes('?') ? '&' : '?';
      const sc = document.createElement('script');
      sc.async = true;
      sc.src = url + sep + cbParam + '=' + cbName;
      let done = false;
      const clean = () => {
        try { delete window[cbName]; } catch (_) { window[cbName] = undefined; }
        if (sc.parentNode) sc.parentNode.removeChild(sc);
      };
      const t = setTimeout(() => {
        if (done) return; done = true; clean(); reject(new Error('接口请求超时'));
      }, timeoutMs);
      window[cbName] = (data) => {
        if (done) return; done = true; clearTimeout(t); clean(); resolve(data);
      };
      sc.onerror = () => {
        if (done) return; done = true; clearTimeout(t); clean(); reject(new Error('脚本加载失败'));
      };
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
    const mkt = exch === 'SH' ? '1' : '0';
    return { secid: `${mkt}.${code}`, code, exch, tsCode: `${code}.${exch}` };
  }

  function isLikelyEtf(code, secTypeName = '', name = '') {
    const c = String(code || '');
    const st = String(secTypeName || '').toUpperCase();
    const nm = String(name || '').toUpperCase();
    if (st.includes('ETF') || st.includes('LOF') || st.includes('基金') || nm.includes('ETF') || nm.includes('LOF')) return true;
    return /^(51|56|58|15|16|501|502)/.test(c);
  }

  async function searchSuggest(query) {
    const q = String(query || '').trim();
    if (!q) return [];
    const url = 'https://searchapi.eastmoney.com/api/suggest/get'
      + '?input=' + encodeURIComponent(q)
      + '&type=14&token=D43BF722C8E33BDC906FB84D85E326E8&count=8';
    const resp = await jsonp(url, 'cb', 5000);
    const list = (resp && resp.QuotationCodeTable && resp.QuotationCodeTable.Data) || [];
    return list.filter(x => {
      const mkt = String(x.MktNum || '');
      const cls = String(x.Classify || '');
      return (mkt === '0' || mkt === '1') && (cls === 'AStock' || cls === 'Fund' || /沪|深|京|ETF|基金|创业|科创/i.test(x.SecurityTypeName || ''));
    }).map(x => {
      const code = String(x.Code || '');
      const exch = String(x.MktNum) === '1' ? 'SH' : (/^(8|4|920)/.test(code) ? 'BJ' : 'SZ');
      return {
        secid: String(x.QuoteID || `${x.MktNum}.${code}`),
        code,
        exch,
        tsCode: `${code}.${exch}`,
        name: String(x.Name || code),
        typeName: String(x.SecurityTypeName || ''),
        isEtf: isLikelyEtf(code, x.SecurityTypeName, x.Name),
      };
    });
  }

  async function fetchQuote(secid) {
    const url = 'https://push2.eastmoney.com/api/qt/stock/get'
      + '?secid=' + encodeURIComponent(secid)
      + '&ut=fa5fd1943c7b386f172d6893dbfba10b&fltt=2&invt=2'
      + '&fields=f43,f44,f45,f46,f47,f48,f50,f57,f58,f60,f116,f117,f127,f162,f164,f167,f168,f170,f173,f183,f184,f185,f186,f187';
    const resp = await jsonp(url, 'cb', 7000);
    const d = resp && resp.data;
    if (!d || (!num(d.f43) && !num(d.f60))) throw new Error('未获取到行情数据，请确认代码有效');
    return {
      code: String(d.f57 || secid.split('.')[1] || ''),
      name: String(d.f58 || secid),
      price: num(d.f43) ?? num(d.f60),
      high: num(d.f44),
      low: num(d.f45),
      open: num(d.f46),
      prevClose: num(d.f60),
      vol: num(d.f47),
      amt: num(d.f48),
      volRatio: num(d.f50),
      mktCap: num(d.f116),
      floatCap: num(d.f117),
      sector: (d.f127 && d.f127 !== '-') ? String(d.f127) : '',
      peDyn: num(d.f162),
      peTtm: num(d.f164) ?? num(d.f162),
      pb: num(d.f167),
      turn: num(d.f168),
      chgPct: num(d.f170),
      roe: num(d.f173),
      revYoY: num(d.f184),
      npYoY: num(d.f185),
      grossMargin: num(d.f186),
      netMargin: num(d.f187),
    };
  }

  async function fetchKline(secid, klt = 101, lmt = 520) {
    const url = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
      + '?secid=' + encodeURIComponent(secid)
      + '&fields1=f1,f2,f3,f4,f5,f6'
      + '&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61'
      + '&klt=' + klt + '&fqt=1&end=20500101&lmt=' + lmt;
    const resp = await jsonp(url, 'cb', 8000);
    const kl = resp && resp.data && resp.data.klines;
    if (!Array.isArray(kl) || kl.length < 15) throw new Error('历史K线数据不足');
    return kl.map(line => {
      const p = String(line).split(',');
      return {
        date: p[0],
        o: Number(p[1]),
        c: Number(p[2]),
        h: Number(p[3]),
        l: Number(p[4]),
        vol: Number(p[5]) || 0,
        amt: Number(p[6]) || 0,
        chgPct: p[8] !== undefined ? Number(p[8]) : 0,
        turn: p[10] !== undefined ? Number(p[10]) : null,
      };
    }).filter(b => isFinite(b.c) && b.c > 0);
  }

  // ---------------- Quantitative Math & Technical Engine ----------------
  function calcSMA(arr, n) {
    return arr.map((_, i) => {
      if (i < n - 1) return null;
      let s = 0;
      for (let j = i - n + 1; j <= i; j++) s += arr[j];
      return s / n;
    });
  }
  function calcEMA(arr, n) {
    const k = 2 / (n + 1);
    const out = [];
    for (let i = 0; i < arr.length; i++) out.push(i === 0 ? arr[0] : (arr[i] * k + out[i - 1] * (1 - k)));
    return out;
  }
  function calcRSI(closes, n = 14) {
    const out = closes.map(() => null);
    let ag = 0, al = 0;
    for (let i = 1; i < closes.length; i++) {
      const d = closes[i] - closes[i - 1];
      const g = d > 0 ? d : 0, l = d < 0 ? -d : 0;
      if (i <= n) {
        ag += g; al += l;
        if (i === n) { ag /= n; al /= n; out[i] = al < 1e-10 ? 100 : (100 - 100 / (1 + ag / al)); }
      } else {
        ag = (ag * (n - 1) + g) / n;
        al = (al * (n - 1) + l) / n;
        out[i] = al < 1e-10 ? 100 : (100 - 100 / (1 + ag / al));
      }
    }
    return out;
  }
  function normCdf(z) {
    // Abramowitz & Stegun 7.1.26 approximation (accuracy < 1.5e-7)
    const sign = z < 0 ? -1 : 1;
    const x = Math.abs(z) / Math.SQRT2;
    const t = 1 / (1 + 0.3275911 * x);
    const a1 = 0.254829592, a2 = -0.284496736, a3 = 1.421413741, a4 = -1.453152027, a5 = 1.061405429;
    const erf = 1 - (((((a5 * t + a4) * t) + a3) * t + a2) * t + a1) * t * Math.exp(-x * x);
    return 0.5 * (1 + sign * erf);
  }
  function quantile(sorted, q) {
    if (!sorted.length) return 0;
    const pos = (sorted.length - 1) * q;
    const lo = Math.floor(pos), hi = Math.ceil(pos);
    return lo === hi ? sorted[lo] : sorted[lo] * (hi - pos) + sorted[hi] * (pos - lo);
  }

  function computeFullIndicators(bars, csiBars) {
    const N = bars.length;
    const closes = bars.map(b => b.c);
    const vols = bars.map(b => b.vol);
    const ma5 = calcSMA(closes, 5);
    const ma10 = calcSMA(closes, 10);
    const ma20 = calcSMA(closes, 20);
    const ma60 = calcSMA(closes, 60);
    const ma120 = calcSMA(closes, 120);
    const ma250 = calcSMA(closes, 250);
    const vma5 = calcSMA(vols, 5);
    const rsi14 = calcRSI(closes, 14);

    // Bollinger Bands (20, 2)
    const bbUp = [], bbLo = [], bbPctB = [];
    for (let i = 0; i < N; i++) {
      if (i < 19 || ma20[i] === null) { bbUp.push(null); bbLo.push(null); bbPctB.push(null); continue; }
      let ss = 0;
      for (let j = i - 19; j <= i; j++) ss += (closes[j] - ma20[i]) ** 2;
      const sd = Math.sqrt(ss / 20);
      const up = ma20[i] + 2 * sd, lo = ma20[i] - 2 * sd;
      bbUp.push(up); bbLo.push(lo);
      bbPctB.push((up - lo) > 1e-8 ? ((closes[i] - lo) / (up - lo)) : 0.5);
    }

    // MACD (12, 26, 9)
    const ema12 = calcEMA(closes, 12), ema26 = calcEMA(closes, 26);
    const dif = ema12.map((v, i) => v - ema26[i]);
    const dea = calcEMA(dif, 9);
    const hist = dif.map((v, i) => (v - dea[i]) * 2);

    // KDJ (9, 3, 3)
    const K = [], D = [], J = [];
    for (let i = 0; i < N; i++) {
      const lo = Math.max(0, i - 8);
      let minL = Infinity, maxH = -Infinity;
      for (let j = lo; j <= i; j++) { if (bars[j].l < minL) minL = bars[j].l; if (bars[j].h > maxH) maxH = bars[j].h; }
      const rsv = (maxH - minL) > 1e-8 ? ((bars[i].c - minL) / (maxH - minL)) * 100 : 50;
      const k = i === 0 ? 50 : (2 / 3) * K[i - 1] + (1 / 3) * rsv;
      const d = i === 0 ? 50 : (2 / 3) * D[i - 1] + (1 / 3) * k;
      K.push(k); D.push(d); J.push(3 * k - 2 * d);
    }

    // Daily returns, volatility, Sharpe, MaxDD, 52W position
    const rets = [];
    for (let i = 1; i < N; i++) rets.push(closes[i] / closes[i - 1] - 1);
    const r60 = rets.slice(-60);
    const mean60 = r60.reduce((a, b) => a + b, 0) / Math.max(1, r60.length);
    const var60 = r60.reduce((a, b) => a + (b - mean60) ** 2, 0) / Math.max(1, r60.length - 1);
    const annVol60 = Math.sqrt(var60 * 252) * 100;

    const r250 = rets.slice(-250);
    const mean250 = r250.reduce((a, b) => a + b, 0) / Math.max(1, r250.length);
    const var250 = r250.reduce((a, b) => a + (b - mean250) ** 2, 0) / Math.max(1, r250.length - 1);
    const annVol250 = Math.sqrt(var250 * 252);
    const sharpe250 = annVol250 > 1e-6 ? ((mean250 * 252 - 0.018) / annVol250) : 0;

    const c250 = closes.slice(-250);
    let peak = -Infinity, maxDD250 = 0, hi52 = -Infinity, lo52 = Infinity;
    for (const c of c250) {
      if (c > peak) peak = c;
      if (c > hi52) hi52 = c;
      if (c < lo52) lo52 = c;
      const dd = (c / peak - 1) * 100;
      if (dd < maxDD250) maxDD250 = dd;
    }
    const lastC = closes[N - 1];
    const pos52w = (hi52 - lo52) > 1e-8 ? ((lastC - lo52) / (hi52 - lo52) * 100) : 50;
    const retN = d => N > d ? ((lastC / closes[N - 1 - d] - 1) * 100) : null;
    const ret5 = retN(5), ret20 = retN(20), ret60 = retN(60), ret120 = retN(120), ret250 = retN(250);

    // Relative Strength & Beta vs CSI300
    let beta60 = null, rs60 = null, rs20 = null;
    if (Array.isArray(csiBars) && csiBars.length >= 65) {
      const csiMap = new Map(csiBars.map(b => [b.date, b.c]));
      const pairs = [];
      for (let i = 1; i < N; i++) {
        const bm0 = csiMap.get(bars[i - 1].date), bm1 = csiMap.get(bars[i].date);
        if (bm0 && bm1 && bm0 > 0) pairs.push([closes[i] / closes[i - 1] - 1, bm1 / bm0 - 1]);
      }
      const p60 = pairs.slice(-60);
      if (p60.length >= 25) {
        const mx = p60.reduce((a, b) => a + b[1], 0) / p60.length;
        const my = p60.reduce((a, b) => a + b[0], 0) / p60.length;
        let cov = 0, vx = 0;
        for (const [y, x] of p60) { cov += (x - mx) * (y - my); vx += (x - mx) ** 2; }
        if (vx > 1e-10) beta60 = cov / vx;
      }
      const bmNow = csiMap.get(bars[N - 1].date);
      const bm20 = N > 20 ? csiMap.get(bars[N - 21].date) : null;
      const bm60 = N > 60 ? csiMap.get(bars[N - 61].date) : null;
      if (bmNow && bm20 && ret20 !== null) rs20 = ret20 - (bmNow / bm20 - 1) * 100;
      if (bmNow && bm60 && ret60 !== null) rs60 = ret60 - (bmNow / bm60 - 1) * 100;
    }

    // Trigger signals for K-line circle annotations
    const signals = [];
    const scanStart = Math.max(2, N - 26);
    let macdGx = -1;
    for (let i = N - 1; i >= scanStart; i--) { if (dif[i] >= dea[i] && dif[i - 1] < dea[i - 1]) { macdGx = i; break; } }
    if (macdGx >= 0) signals.push({ type: 'macd_gx', idx: macdGx, pane: 'macd', color: '#f59e0b', label: 'MACD金叉', detail: `DIF(${dif[macdGx].toFixed(2)}) 上穿 DEA(${dea[macdGx].toFixed(2)})` });
    else if (dif[N - 1] > dea[N - 1]) signals.push({ type: 'macd_bull', idx: N - 1, pane: 'macd', color: '#f59e0b', label: 'MACD多头', detail: `DIF(${dif[N - 1].toFixed(2)}) > DEA(${dea[N - 1].toFixed(2)})` });

    let kdjGx = -1;
    for (let i = N - 1; i >= scanStart; i--) { if (K[i] >= D[i] && K[i - 1] < D[i - 1]) { kdjGx = i; break; } }
    if (kdjGx >= 0) signals.push({ type: 'kdj_gx', idx: kdjGx, pane: 'kdj', color: '#8b5cf6', label: 'KDJ金叉', detail: `K(${K[kdjGx].toFixed(1)}) 上穿 D(${D[kdjGx].toFixed(1)})` });

    let breakIdx = -1;
    for (let i = N - 1; i >= Math.max(20, N - 16); i--) {
      const vr = (vma5[i - 1] && vma5[i - 1] > 0) ? (vols[i] / vma5[i - 1]) : 1;
      if (vr >= 1.5 && bars[i].c >= bars[i].o && ma20[i] && bars[i].c > ma20[i]) { breakIdx = i; break; }
    }
    if (breakIdx >= 0) {
      const vr = (vma5[breakIdx - 1] && vma5[breakIdx - 1] > 0) ? (vols[breakIdx] / vma5[breakIdx - 1]) : 1;
      signals.push({ type: 'vol_break', idx: breakIdx, pane: 'vol', color: '#dc2626', label: `放量起爆 ${vr.toFixed(1)}x`, detail: `成交量达5日均量 ${vr.toFixed(2)} 倍且站上 MA20` });
    }

    let divPair = null;
    if (N >= 35) {
      const winA = Math.max(5, N - 35), mid = N - 16;
      let i1 = winA, i2 = mid;
      for (let i = winA; i < mid; i++) if (bars[i].l < bars[i1].l) i1 = i;
      for (let i = mid; i < N - 1; i++) if (bars[i].l < bars[i2].l) i2 = i;
      if (bars[i2].l < bars[i1].l * 0.995 && dif[i2] > dif[i1] + 0.02) {
        divPair = { i1, i2 };
        signals.push({ type: 'div_bot', idx: i2, pane: 'macd', color: '#06b6d4', label: 'MACD底背离', detail: `价格新低(¥${bars[i2].l.toFixed(2)})但 DIF 抬高` });
      }
    }
    signals.push({
      type: 'rec_now', idx: N - 1, pane: 'main', color: '#ef4444',
      label: (ma5[N - 1] && ma20[N - 1] && ma5[N - 1] >= ma20[N - 1]) ? '最新均线多头位' : '当前诊断基准点',
      detail: `收 ¥${lastC.toFixed(3)} (${sfmt(bars[N - 1].chgPct, 2, '%')}) · RSI14=${fmt(rsi14[N - 1], 1)}`,
    });

    const vrNow = (vma5[N - 2] && vma5[N - 2] > 0) ? (vols[N - 1] / vma5[N - 2]) : 1.0;

    return {
      ma5, ma10, ma20, ma60, ma120, ma250, vma5, rsi14, bbUp, bbLo, bbPctB, dif, dea, hist, K, D, J,
      annVol60, sharpe250, maxDD250, hi52, lo52, pos52w,
      ret5, ret20, ret60, ret120, ret250, beta60, rs20, rs60, vrNow,
      signals, divPair,
    };
  }

  // ---------------- 6 Investment Masters Committee ----------------
  function evaluateSixMasters(meta, q, ind, isEtf) {
    const N = meta.dailyBars.length;
    const c = meta.dailyBars[N - 1].c;
    const ma20 = ind.ma20[N - 1], ma60 = ind.ma60[N - 1], ma250 = ind.ma250[N - 1];
    const rsi = ind.rsi14[N - 1] ?? 50;
    const pctB = ind.bbPctB[N - 1] ?? 0.5;
    const capYi = q.mktCap ? (q.mktCap / 1e8) : null;
    const qdiiPrem = QDII_PREMIUMS[meta.tsCode] ?? null;

    const mk = (id, name, icon, style, score, reasons) => {
      const s = Math.round(clamp(score, 5, 98));
      const verdict = s >= 68 ? '推荐' : (s >= 48 ? '观望' : '不推荐');
      const cls = s >= 68 ? 'b-danger' : (s >= 48 ? 'b-neu' : 'b-ok');
      return { id, name, icon, style, score: s, verdict, cls, reason: reasons.join('；') };
    };

    // 1. 巴菲特 (Moat / Quality Value)
    let sBuf = 52; const rBuf = [];
    if (!isEtf) {
      if (q.roe !== null) {
        if (q.roe >= 18) { sBuf += 20; rBuf.push(`ROE ${q.roe.toFixed(1)}% 护城河极深`); }
        else if (q.roe >= 12) { sBuf += 10; rBuf.push(`ROE ${q.roe.toFixed(1)}% 盈利质量稳健`); }
        else if (q.roe < 6) { sBuf -= 16; rBuf.push(`ROE 仅 ${q.roe.toFixed(1)}% 资本回报偏弱`); }
      }
      if (q.grossMargin !== null) {
        if (q.grossMargin >= 40) { sBuf += 10; rBuf.push(`毛利率 ${q.grossMargin.toFixed(1)}% 具定价权`); }
        else if (q.grossMargin < 15) { sBuf -= 8; rBuf.push(`毛利率 ${q.grossMargin.toFixed(1)}% 偏薄`); }
      }
      if (q.peTtm !== null) {
        if (q.peTtm > 0 && q.peTtm <= 22) { sBuf += 10; rBuf.push(`PE(TTM) ${q.peTtm.toFixed(1)}x 估值合理`); }
        else if (q.peTtm > 45 || q.peTtm < 0) { sBuf -= 16; rBuf.push(`PE ${q.peTtm.toFixed(1)}x 缺乏安全价格`); }
      }
      if (ind.maxDD250 < -35) { sBuf -= 8; rBuf.push(`近一年最大回撤 ${ind.maxDD250.toFixed(1)}% 波动偏大`); }
    } else {
      if (capYi !== null && capYi >= 50) { sBuf += 14; rBuf.push(`ETF 规模 ¥${capYi.toFixed(1)}亿 流动性充裕`); }
      else if (capYi !== null && capYi < 5) { sBuf -= 12; rBuf.push(`规模仅 ¥${capYi.toFixed(1)}亿 偏小`); }
      if (ind.sharpe250 >= 0.8) { sBuf += 18; rBuf.push(`近1年夏普 ${ind.sharpe250.toFixed(2)} 复利效率优秀`); }
      else if (ind.sharpe250 < 0) { sBuf -= 14; rBuf.push(`近1年夏普 ${ind.sharpe250.toFixed(2)} 跑输无风险利率`); }
      if (ind.annVol60 <= 16) { sBuf += 10; rBuf.push(`60D 年化波动 ${ind.annVol60.toFixed(1)}% 稳健适合长期持有`); }
      if (qdiiPrem !== null && qdiiPrem >= 8) { sBuf -= 25; rBuf.push(`⚠️ 场内溢价 +${qdiiPrem.toFixed(1)}% 严重透支`); }
    }
    if (!rBuf.length) rBuf.push('财务与长期复利数据中性');

    // 2. 格雷厄姆 (Margin of Safety / Deep Value)
    let sGra = 50; const rGra = [];
    if (!isEtf && q.peTtm !== null && q.pb !== null && q.peTtm > 0 && q.pb > 0) {
      const gProd = q.peTtm * q.pb;
      if (gProd <= 25) { sGra += 24; rGra.push(`PE×PB=${gProd.toFixed(1)} 落入深度价值安全区`); }
      else if (gProd <= 60) { sGra += 8; rGra.push(`PE×PB=${gProd.toFixed(1)} 估值适中`); }
      else { sGra -= 16; rGra.push(`PE×PB=${gProd.toFixed(1)} 偏高、安全边际不足`); }
    } else if (isEtf) {
      if (ind.maxDD250 >= -12) { sGra += 14; rGra.push(`近1年最大回撤仅 ${ind.maxDD250.toFixed(1)}% 防守垫厚实`); }
      else if (ind.maxDD250 < -25) { sGra -= 12; rGra.push(`最大回撤 ${ind.maxDD250.toFixed(1)}% 下行风险偏大`); }
    }
    if (ind.pos52w <= 32) { sGra += 16; rGra.push(`处于52周 ${ind.pos52w.toFixed(0)}% 低位具备估值保护`); }
    else if (ind.pos52w >= 88) { sGra -= 14; rGra.push(`处于52周 ${ind.pos52w.toFixed(0)}% 高位追高安全边际薄`); }
    else { rGra.push(`处于52周 ${ind.pos52w.toFixed(0)}% 中位区`); }
    if (qdiiPrem !== null && qdiiPrem >= 5) { sGra -= 22; rGra.push(`场内溢价 +${qdiiPrem.toFixed(1)}% 违背折价买资产原则`); }

    // 3. 威廉·欧奈尔 (CANSLIM Trend & Breakout)
    let sOne = 48; const rOne = [];
    const aboveMa60 = ma60 && c > ma60, aboveMa250 = ma250 && c > ma250;
    if (aboveMa60 && aboveMa250) { sOne += 18; rOne.push('股价稳居60日与年线上方，处于第二阶段上升通道'); }
    else if (aboveMa60) { sOne += 8; rOne.push('站上60日中期均线'); }
    else { sOne -= 15; rOne.push('跌破60日线，暂不符合欧奈尔右侧趋势标准'); }
    if (ind.rs60 !== null) {
      if (ind.rs60 >= 6) { sOne += 16; rOne.push(`60D 相对沪深300 RS ${sfmt(ind.rs60, 1, '%')} 领涨强势`); }
      else if (ind.rs60 < -6) { sOne -= 14; rOne.push(`60D 跑输沪深300 ${sfmt(ind.rs60, 1, '%')} 弱势落后`); }
    }
    if (!isEtf && q.npYoY !== null) {
      if (q.npYoY >= 20) { sOne += 12; rOne.push(`净利同比 ${sfmt(q.npYoY, 1, '%')} 具备业绩爆发力`); }
      else if (q.npYoY < -10) { sOne -= 10; rOne.push(`净利同比 ${sfmt(q.npYoY, 1, '%')} 业绩拖累`); }
    }
    if (ind.vrNow >= 1.4 && meta.dailyBars[N - 1].chgPct > 0) { sOne += 8; rOne.push(`量比 ${ind.vrNow.toFixed(2)} 放量上攻`); }

    // 4. 彼得·林奇 (GARP / PEG Growth)
    let sLyn = 50; const rLyn = [];
    if (!isEtf) {
      if (q.peTtm !== null && q.npYoY !== null && q.peTtm > 0 && q.npYoY > 5) {
        const peg = q.peTtm / q.npYoY;
        if (peg <= 1.0) { sLyn += 24; rLyn.push(`估算 PEG=${peg.toFixed(2)} (≤1) 成长性价比极佳`); }
        else if (peg <= 1.8) { sLyn += 10; rLyn.push(`估算 PEG=${peg.toFixed(2)} 成长估值匹配`); }
        else { sLyn -= 12; rLyn.push(`估算 PEG=${peg.toFixed(2)} 偏贵`); }
      } else if (q.npYoY !== null && q.npYoY < 0) {
        sLyn -= 14; rLyn.push(`净利同比 ${sfmt(q.npYoY, 1, '%')} 成长失速`);
      }
      if (q.revYoY !== null) {
        if (q.revYoY >= 15) { sLyn += 10; rLyn.push(`营收同比 +${q.revYoY.toFixed(1)}% 扩张强劲`); }
        else if (q.revYoY < 0) { sLyn -= 8; rLyn.push(`营收同比 ${q.revYoY.toFixed(1)}% 收缩`); }
      }
    } else {
      if (ind.ret120 !== null && ind.ret120 > 8) { sLyn += 16; rLyn.push(`近半年涨幅 ${sfmt(ind.ret120, 1, '%')} 赛道景气向上`); }
      else if (ind.ret120 !== null && ind.ret120 < -8) { sLyn -= 12; rLyn.push(`近半年回落 ${sfmt(ind.ret120, 1, '%')} 景气承压`); }
      if (ind.ret60 !== null) rLyn.push(`近季度收益 ${sfmt(ind.ret60, 1, '%')}`);
    }
    if (!rLyn.length) rLyn.push('成长与估值节奏中性');

    // 5. 瑞·达利欧 (All-Weather Risk Parity & Diversification)
    let sDal = 52; const rDal = [];
    if (ind.annVol60 <= 14) { sDal += 18; rDal.push(`60D 年化波动 ${ind.annVol60.toFixed(1)}% 极度稳健，适合作为压舱石`); }
    else if (ind.annVol60 <= 26) { sDal += 6; rDal.push(`60D 波动 ${ind.annVol60.toFixed(1)}% 风险可控`); }
    else if (ind.annVol60 >= 40) { sDal -= 18; rDal.push(`60D 波动高达 ${ind.annVol60.toFixed(1)}%，须严控仓位权重`); }
    if (ind.beta60 !== null) {
      if (ind.beta60 <= 0.45) { sDal += 16; rDal.push(`相对沪深300 β=${ind.beta60.toFixed(2)} 低相关性，正交分散价值高`); }
      else if (ind.beta60 >= 1.35) { sDal -= 10; rDal.push(`β=${ind.beta60.toFixed(2)} 高弹性，熊市敞口大`); }
      else rDal.push(`β=${ind.beta60.toFixed(2)} 与大盘同步`);
    }
    if (ind.sharpe250 >= 0.7) { sDal += 10; rDal.push(`风险调整收益(夏普 ${ind.sharpe250.toFixed(2)})达全天候标准`); }

    // 6. 西蒙斯 (Quant Statistical Arbitrage & Multi-Factor)
    let sSim = 50; const rSim = [];
    const macdBull = ind.dif[N - 1] > ind.dea[N - 1];
    const kdjBull = ind.K[N - 1] > ind.D[N - 1];
    if (macdBull && kdjBull) { sSim += 14; rSim.push('MACD 与 KDJ 双多头共振'); }
    else if (!macdBull && !kdjBull) { sSim -= 14; rSim.push('MACD 与 KDJ 双空头压制'); }
    if (rsi <= 32) { sSim += 12; rSim.push(`RSI14=${rsi.toFixed(1)} 统计超卖具反弹均值回归张力`); }
    else if (rsi >= 75) { sSim -= 14; rSim.push(`RSI14=${rsi.toFixed(1)} 短期统计超买、回调概率升`); }
    else { rSim.push(`RSI14=${rsi.toFixed(1)} 处于统计健康区`); }
    if (ind.ret60 !== null && ind.ret20 !== null) {
      if (ind.ret60 > 3 && ind.ret20 > -3 && ind.ret20 < 15) { sSim += 10; rSim.push('中期动量正向且短期未过度乖离'); }
      else if (ind.ret60 < -10 && ind.ret20 < -5) { sSim -= 10; rSim.push('中短期动量双负，左侧接飞刀胜率低'); }
    }
    if (pctB > 0.96) { sSim -= 6; rSim.push(`布林带 %B=${(pctB * 100).toFixed(0)}% 触及上轨`); }

    return [
      mk('buffett', '巴菲特', '🏛️', '质量护城河 · 长期复利', sBuf, rBuf),
      mk('graham', '格雷厄姆', '📐', '深度价值 · 安全边际', sGra, rGra),
      mk('oneil', '威廉·欧奈尔', '🚀', 'CANSLIM · 右侧动量突破', sOne, rOne),
      mk('lynch', '彼得·林奇', '🌱', 'GARP · 成长性价比', sLyn, rLyn),
      mk('dalio', '瑞·达利欧', '🌊', '全天候 · 波动与风险平价', sDal, rDal),
      mk('simons', '西蒙斯', '🧮', '量化多因子 · 统计期望', sSim, rSim),
    ];
  }

  // ---------------- Dual-Model Horizon Up/Down Probabilities ----------------
  function computeHorizonProbabilities(bars, ind, scores, isEtf) {
    const N = bars.length;
    const closes = bars.map(b => b.c);
    const volAnn = Math.max(0.06, Math.min(0.95, (ind.annVol60 || 22) / 100));

    // Feature vector at bar i: [trendAboveMa20, rsiNorm, bbPctB]
    const feat = i => {
      const t = (ind.ma20[i] && ind.ma20[i] > 0) ? clamp((closes[i] / ind.ma20[i] - 1) * 10, -2, 2) : 0;
      const r = ind.rsi14[i] !== null ? ((ind.rsi14[i] - 50) / 25) : 0;
      const b = ind.bbPctB[i] !== null ? ((ind.bbPctB[i] - 0.5) * 2) : 0;
      return [t, r, b];
    };
    const fNow = feat(N - 1);

    const horizons = [
      {
        key: 'short', label: '⚡ 短期', timeTag: '未来 5 个交易日（约 1 周）', days: 5,
        // Short term driven mainly by technicals, mean-reversion if overbought, and recent volume/momentum
        factorEdge: ((scores.tech - 50) * 0.55 + (scores.trend - 50) * 0.30 + ((ind.rsi14[N - 1] > 74 ? -12 : (ind.rsi14[N - 1] < 28 ? 10 : 0)))),
        driverHint: '主导因子：MACD/KDJ 动量、量比与 RSI 短期超买/超卖回归',
      },
      {
        key: 'medium', label: '📈 中期', timeTag: '未来 20 个交易日（约 1 个月）', days: 20,
        factorEdge: ((scores.trend - 50) * 0.45 + (scores.tech - 50) * 0.25 + (scores.masters - 50) * 0.30),
        driverHint: '主导因子：MA20/MA60 中期趋势、相对沪深300 RS 与资金持续性',
      },
      {
        key: 'medlong', label: '🧭 中长期', timeTag: '未来 60 个交易日（约 1 季度）', days: 60,
        factorEdge: ((scores.trend - 50) * 0.35 + (scores.fund - 50) * 0.35 + (scores.masters - 50) * 0.30),
        driverHint: isEtf ? '主导因子：ETF 季度动量、风险调整夏普与大类资产周期' : '主导因子：季报景气度、盈利增速与中期趋势共振',
      },
      {
        key: 'long', label: '🏛️ 长期', timeTag: '未来 120–250 交易日（约半年–1年）', days: 120,
        factorEdge: ((scores.fund - 50) * 0.50 + (scores.masters - 50) * 0.35 + (scores.trend - 50) * 0.15),
        driverHint: isEtf ? '主导因子：长期低波复利效率、估值/溢价保护垫与全天候分散力' : '主导因子：ROE 护城河、估值安全边际(PE/PB/PEG)与长期复利',
      },
    ];

    return horizons.map(h => {
      // 1. Empirical state-analog win rate from this security's own real history
      const analogRets = [];
      const maxI = N - 1 - h.days;
      if (maxI > 25) {
        const dists = [];
        for (let i = 20; i <= maxI; i++) {
          const fi = feat(i);
          const dist = Math.hypot(fi[0] - fNow[0], fi[1] - fNow[1], fi[2] - fNow[2]);
          const fwd = (closes[i + h.days] / closes[i] - 1) * 100;
          dists.push({ dist, fwd });
        }
        dists.sort((a, b) => a.dist - b.dist);
        const takeK = Math.min(Math.max(18, Math.floor(dists.length * 0.25)), Math.min(90, dists.length));
        for (let k = 0; k < takeK; k++) analogRets.push(dists[k].fwd);
      }
      const nSamp = analogRets.length;
      const empWin = nSamp > 0 ? (analogRets.filter(x => x > 0).length / nSamp) : 0.5;
      analogRets.sort((a, b) => a - b);
      const q25 = nSamp >= 8 ? quantile(analogRets, 0.25) : -(volAnn * Math.sqrt(h.days / 252) * 67);
      const q50 = nSamp >= 8 ? quantile(analogRets, 0.50) : 0;
      const q75 = nSamp >= 8 ? quantile(analogRets, 0.75) : (volAnn * Math.sqrt(h.days / 252) * 67);

      // 2. Factor-Drift Normal CDF calibration: mu_ann mapped cleanly from factorEdge
      const muAnn = clamp(h.factorEdge * 0.0045, -0.24, 0.24) + (isEtf ? 0.025 : 0.02);
      const T = h.days / 252;
      const z = (muAnn * T) / Math.max(0.015, volAnn * Math.sqrt(T));
      const modelWin = normCdf(z);

      // 3. Empirical Bayes blend (prevents overfitting on small samples & keeps probabilities honest)
      const wEmp = nSamp > 0 ? (nSamp / (nSamp + 32)) * 0.55 : 0;
      const rawUp = (wEmp * empWin + (1 - wEmp) * modelWin) * 100;
      const upPct = Number(clamp(rawUp, 12, 88).toFixed(1));
      const dnPct = Number((100 - upPct).toFixed(1));

      return {
        ...h,
        upPct,
        dnPct,
        empWinPct: nSamp > 0 ? Number((empWin * 100).toFixed(1)) : null,
        nSamp,
        q25: Number(q25.toFixed(1)),
        q50: Number(q50.toFixed(1)),
        q75: Number(q75.toFixed(1)),
      };
    });
  }

  // ---------------- Embedded 4-Pane K-Line Renderer with Circles ----------------
  function renderEmbeddedKline(bars, ind) {
    const SHOW = Math.min(68, bars.length);
    const off = bars.length - SHOW;
    const vb = bars.slice(off);
    const sl = a => a.slice(off);
    const ma5 = sl(ind.ma5), ma10 = sl(ind.ma10), ma20 = sl(ind.ma20), ma60 = sl(ind.ma60), vma5 = sl(ind.vma5);
    const dif = sl(ind.dif), dea = sl(ind.dea), hist = sl(ind.hist), K = sl(ind.K), D = sl(ind.D), J = sl(ind.J);

    const isDark = document.documentElement.classList.contains('cn-dark');
    const gridCol = isDark ? '#1e293b' : '#eef2f6';
    const txtCol = isDark ? '#94a3b8' : '#64748b';
    const upCol = '#dc2626', dnCol = '#16a34a';

    const W = 1040, pl = 58, pr = 18;
    const mainTop = 18, mainH = 230;
    const volTop = mainTop + mainH + 22, volH = 66;
    const macdTop = volTop + volH + 24, macdH = 80;
    const kdjTop = macdTop + macdH + 24, kdjH = 76;
    const H = kdjTop + kdjH + 24;
    const pw = W - pl - pr, step = pw / SHOW, cw = Math.max(3, Math.min(10, step * 0.66));
    const xOf = i => pl + (i + 0.5) * step;

    let pMin = Infinity, pMax = -Infinity;
    vb.forEach((b, i) => {
      pMin = Math.min(pMin, b.l); pMax = Math.max(pMax, b.h);
      [ma5[i], ma10[i], ma20[i], ma60[i]].forEach(v => { if (v !== null) { pMin = Math.min(pMin, v); pMax = Math.max(pMax, v); } });
    });
    const pPad = Math.max((pMax - pMin) * 0.08, pMax * 0.01);
    pMin -= pPad; pMax += pPad;
    const yP = v => mainTop + mainH - ((v - pMin) / Math.max(pMax - pMin, 1e-6)) * mainH;
    const vMax = Math.max(...vb.map(b => b.vol), 1) * 1.15;
    const yV = v => volTop + volH - (v / vMax) * volH;
    let mAbs = 0.05;
    for (let i = 0; i < SHOW; i++) mAbs = Math.max(mAbs, Math.abs(dif[i]), Math.abs(dea[i]), Math.abs(hist[i]));
    mAbs *= 1.18;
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

    const dtStep = Math.max(1, Math.floor(SHOW / 7));
    for (let i = 0; i < SHOW; i += dtStep) {
      const lbl = vb[i].date.length > 10 ? vb[i].date.slice(5, 16) : vb[i].date.slice(5);
      g += `<text x="${xOf(i).toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="10" fill="${txtCol}">${esc(lbl)}</text>`;
    }

    for (let i = 0; i < SHOW; i++) {
      const b = vb[i], x = xOf(i), isUp = b.c >= b.o, col = isUp ? upCol : dnCol;
      g += `<line x1="${x.toFixed(1)}" y1="${yP(b.h).toFixed(1)}" x2="${x.toFixed(1)}" y2="${yP(b.l).toFixed(1)}" stroke="${col}" stroke-width="1.2"/>`;
      const top = Math.min(yP(b.o), yP(b.c)), bh = Math.max(1.4, Math.abs(yP(b.c) - yP(b.o)));
      g += `<rect x="${(x - cw / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${cw.toFixed(1)}" height="${bh.toFixed(1)}" fill="${col}" rx="0.6"/>`;
      const yv = yV(b.vol);
      g += `<rect x="${(x - cw / 2).toFixed(1)}" y="${yv.toFixed(1)}" width="${cw.toFixed(1)}" height="${Math.max(1, volTop + volH - yv).toFixed(1)}" fill="${col}" opacity="0.72"/>`;
      const hv = hist[i], y0 = yM(0), yhM = yM(hv);
      g += `<rect x="${(x - cw * 0.36).toFixed(1)}" y="${Math.min(y0, yhM).toFixed(1)}" width="${(cw * 0.72).toFixed(1)}" height="${Math.max(1, Math.abs(yhM - y0)).toFixed(1)}" fill="${hv >= 0 ? upCol : dnCol}" opacity="0.65"/>`;
    }

    const poly = (arr, yFn, col, sw = 1.35) => {
      let d = '';
      for (let i = 0; i < arr.length; i++) {
        if (arr[i] === null || !isFinite(arr[i])) continue;
        d += (d ? 'L' : 'M') + xOf(i).toFixed(1) + ',' + yFn(arr[i]).toFixed(1) + ' ';
      }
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
      const li = sig.idx - off;
      if (li < 0 || li >= SHOW) return;
      const cx = xOf(li), b = vb[li], cyM = yP((b.h + b.l) / 2);
      const rMain = sig.type === 'rec_now' ? 16 : 13.5;
      g += `<circle cx="${cx.toFixed(1)}" cy="${cyM.toFixed(1)}" r="${rMain}" fill="${sig.color}" fill-opacity="0.14" stroke="${sig.color}" stroke-width="2.3" stroke-dasharray="${sig.type === 'rec_now' ? '' : '4 2.5'}"${sig.type === 'rec_now' ? ' class="diag-pulse"' : ''}/>`;
      if (sig.type === 'rec_now') g += `<circle cx="${cx.toFixed(1)}" cy="${cyM.toFixed(1)}" r="22" fill="none" stroke="${sig.color}" stroke-width="1.3" stroke-opacity="0.55" class="diag-pulse"/>`;
      let ty = Math.max(mainTop + 14, yP(b.h) - 18);
      for (const prev of placed) if (Math.abs(prev.x - cx) < 95 && Math.abs(prev.y - ty) < 18) ty = Math.min(mainTop + mainH - 12, prev.y + 18);
      placed.push({ x: cx, y: ty });
      const alignEnd = cx > W - 135, alignStart = cx < pl + 80;
      const tx = alignEnd ? cx - 10 : (alignStart ? cx + 10 : cx);
      const anchor = alignEnd ? 'end' : (alignStart ? 'start' : 'middle');
      g += `<text x="${tx.toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="${anchor}" font-size="10.5" font-weight="800" fill="${sig.color}">⭕ ${esc(sig.label)}</text>`;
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
        const mx = ((ev.clientX - rect.left) / rect.width) * W;
        const idx = clamp(Math.floor((mx - pl) / step), 0, SHOW - 1);
        const b = vb[idx], cx = xOf(idx);
        cross.setAttribute('x1', cx.toFixed(1)); cross.setAttribute('x2', cx.toFixed(1));
        cross.style.display = 'block'; tip.style.display = 'block';
        const dP = b.c < 10 ? 3 : 2;
        tip.innerHTML = `<strong>${esc(b.date)}</strong> · 开 ${b.o.toFixed(dP)} 高 ${b.h.toFixed(dP)} 低 ${b.l.toFixed(dP)} 收 <strong style="color:${b.c >= b.o ? '#dc2626' : '#16a34a'}">${b.c.toFixed(dP)} (${sfmt(b.chgPct, 2, '%')})</strong>${b.turn !== null ? ' · 换手 ' + b.turn.toFixed(2) + '%' : ''} · DIF ${dif[idx].toFixed(2)} / K ${K[idx].toFixed(1)} D ${D[idx].toFixed(1)}`;
      });
      hit.addEventListener('mouseleave', () => { cross.style.display = 'none'; tip.style.display = 'none'; });
    }
    document.getElementById('diagKlineReasons').innerHTML = ind.signals.map(sig => {
      const dt = bars[sig.idx] ? bars[sig.idx].date : '';
      return `<div class="k-rcard" style="border-left:3.5px solid ${sig.color}"><div style="font-weight:800;color:${sig.color}">⭕ ${esc(sig.label)} <span class="muted" style="font-weight:500;font-size:10.5px">@ ${esc(dt)}</span></div><div style="margin-top:2px">${esc(sig.detail)}</div></div>`;
    }).join('');
  }

  // ---------------- Main Diagnosis Orchestrator ----------------
  async function runDiagnosis(rawInput) {
    const qStr = String(rawInput || '').trim();
    if (!qStr) return;
    const status = document.getElementById('diagStatus');
    const results = document.getElementById('diagResults');
    status.style.display = 'block';
    status.innerHTML = `<div class="card"><div class="card-b" style="text-align:center;padding:28px;color:#2563eb;font-weight:700">⏳ 正在实时拉取「${esc(qStr)}」前复权行情、520 日 K 线、沪深300 基准与 6 大师投委会评分…</div></div>`;
    results.style.display = 'none';

    try {
      let target = guessSecidFromCode(qStr);
      let sugInfo = null;
      if (!target) {
        const list = await searchSuggest(qStr);
        if (!list.length) throw new Error(`未找到匹配的 A 股或 ETF：「${qStr}」，请尝试输入 6 位代码（如 600519 或 512890）`);
        sugInfo = list[0];
        target = { secid: sugInfo.secid, code: sugInfo.code, exch: sugInfo.exch, tsCode: sugInfo.tsCode };
      }

      const [quote, dailyBars, csiBars] = await Promise.all([
        fetchQuote(target.secid),
        fetchKline(target.secid, 101, 520),
        fetchKline('1.000300', 101, 520).catch(() => []),
      ]);

      const isEtf = isLikelyEtf(target.code, sugInfo && sugInfo.typeName, quote.name);
      const ind = computeFullIndicators(dailyBars, csiBars);
      const N = dailyBars.length;
      const lastBar = dailyBars[N - 1];
      const c = quote.price ?? lastBar.c;
      const dP = c < 10 ? 3 : 2;

      CUR_ITEM = { ...target, name: quote.name, isEtf, quote, dailyBars, csiBars, ind };
      CUR_KLT = 101;
      document.getElementById('diagInput').value = `${target.tsCode} ${quote.name}`;

      // 4 Pillar Scores (0-100)
      let trendScore = 50;
      if (ind.ma20[N - 1] && c > ind.ma20[N - 1]) trendScore += 12; else trendScore -= 10;
      if (ind.ma60[N - 1] && c > ind.ma60[N - 1]) trendScore += 12; else trendScore -= 10;
      if (ind.ma250[N - 1] && c > ind.ma250[N - 1]) trendScore += 10; else trendScore -= 8;
      if (ind.rs60 !== null) trendScore += clamp(ind.rs60 * 0.9, -15, 15);
      trendScore = Math.round(clamp(trendScore, 5, 98));

      let techScore = 50;
      if (ind.dif[N - 1] > ind.dea[N - 1]) techScore += 12; else techScore -= 10;
      if (ind.hist[N - 1] > 0 && ind.hist[N - 1] >= ind.hist[N - 2]) techScore += 8;
      if (ind.K[N - 1] > ind.D[N - 1]) techScore += 10; else techScore -= 8;
      const rsiNow = ind.rsi14[N - 1] ?? 50;
      if (rsiNow >= 42 && rsiNow <= 68) techScore += 10;
      else if (rsiNow >= 78) techScore -= 12;
      else if (rsiNow <= 28) techScore += 6;
      if (ind.vrNow >= 1.3 && lastBar.chgPct > 0) techScore += 8;
      techScore = Math.round(clamp(techScore, 5, 98));

      let fundScore = 50;
      const qdiiPrem = QDII_PREMIUMS[target.tsCode] ?? null;
      if (!isEtf) {
        if (quote.roe !== null) fundScore += quote.roe >= 15 ? 16 : (quote.roe >= 8 ? 6 : -12);
        if (quote.peTtm !== null) fundScore += (quote.peTtm > 0 && quote.peTtm <= 25) ? 12 : ((quote.peTtm > 55 || quote.peTtm < 0) ? -14 : 0);
        if (quote.npYoY !== null) fundScore += quote.npYoY >= 15 ? 12 : (quote.npYoY < -10 ? -12 : 0);
        if (quote.grossMargin !== null && quote.grossMargin >= 35) fundScore += 8;
      } else {
        const capYi = quote.mktCap ? quote.mktCap / 1e8 : 0;
        if (capYi >= 50) fundScore += 12; else if (capYi < 5) fundScore -= 10;
        if (ind.sharpe250 >= 0.8) fundScore += 18; else if (ind.sharpe250 < 0) fundScore -= 14;
        if (ind.annVol60 <= 18) fundScore += 10; else if (ind.annVol60 >= 38) fundScore -= 10;
        if (qdiiPrem !== null && qdiiPrem >= 8) fundScore -= 28;
      }
      fundScore = Math.round(clamp(fundScore, 5, 98));

      const masters = evaluateSixMasters(CUR_ITEM, quote, ind, isEtf);
      const mastersScore = Math.round(masters.reduce((a, m) => a + m.score, 0) / masters.length);
      const totalScore = Math.round(trendScore * 0.30 + techScore * 0.25 + fundScore * 0.25 + mastersScore * 0.20);

      // Hard A-share Risk Checks
      const isSt = /ST|退/.test(quote.name.toUpperCase());
      const isBj = target.exch === 'BJ';
      const lotCost = c * 100;
      const overSingleCap500k = !isEtf && lotCost > 50000;
      let adjTotal = totalScore;
      if (isSt) adjTotal = Math.min(adjTotal, 25);
      if (qdiiPrem !== null && qdiiPrem >= 8) adjTotal = Math.min(adjTotal, 38);

      let verdictLabel = '中性观望（等待更明确信号）', verdictCls = 'v-hold', dialCol = '#475569';
      if (adjTotal >= 76) { verdictLabel = '🔥 强烈推荐（多维共振偏多）'; verdictCls = 'v-strong-buy'; dialCol = '#dc2626'; }
      else if (adjTotal >= 62) { verdictLabel = '✅ 偏多推荐（可择机分批配置）'; verdictCls = 'v-buy'; dialCol = '#ea580c'; }
      else if (adjTotal <= 34) { verdictLabel = '🛑 强烈回避（风控/趋势亮红灯）'; verdictCls = 'v-strong-avoid'; dialCol = '#15803d'; }
      else if (adjTotal <= 47) { verdictLabel = '⚠️ 谨慎回避（胜率偏弱）'; verdictCls = 'v-avoid'; dialCol = '#059669'; }

      const probs = computeHorizonProbabilities(dailyBars, ind, { trend: trendScore, tech: techScore, fund: fundScore, masters: mastersScore }, isEtf);

      // Render 1: Header & Verdict
      document.getElementById('resHeaderTitle').innerHTML = `${isEtf ? '📦 ETF' : '🏢 个股'} · ${esc(target.tsCode)} ${esc(quote.name)} <span class="${(quote.chgPct ?? 0) >= 0 ? 'up' : 'down'}" style="margin-left:6px">¥${c.toFixed(dP)} (${sfmt(quote.chgPct, 2, '%')})</span>`;
      document.getElementById('resHeaderMeta').textContent = `${quote.sector ? '所属板块：' + quote.sector + ' · ' : ''}数据日期：${lastBar.date} · 已拉取 ${N} 日前复权历史`;

      const recCnt = masters.filter(m => m.verdict === '推荐').length;
      const holdCnt = masters.filter(m => m.verdict === '观望').length;
      const noCnt = masters.filter(m => m.verdict === '不推荐').length;

      const pills = [
        `<span class="badge b-info">${isEtf ? '📦 场内ETF（免0.05%印花税）' : '🏢 A股个股（卖出0.05%印花税）'}</span>`,
        `<span class="badge ${isSt ? 'b-danger' : 'b-ok'}">${isSt ? '🛑 ST/退市警示（硬风控禁买）' : '✅ 非ST正常标的'}</span>`,
        isBj ? `<span class="badge b-warn">⚠️ 北交所 ±30% 高波动（本系统风控屏蔽）</span>` : `<span class="badge b-neu">涨跌停板 ${/^(300|301|688|689)/.test(target.code) ? '±20%' : '±10%'}</span>`,
        `<span class="badge ${overSingleCap500k ? 'b-warn' : 'b-ok'}">1手(100股)需 ¥${lotCost.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}${overSingleCap500k ? '（超50万账户10%单股上限）' : '（50万账户可买）'}</span>`,
      ];
      if (qdiiPrem !== null) pills.push(`<span class="badge ${qdiiPrem >= 8 ? 'b-danger' : 'b-warn'}">⚠️ QDII场内溢价 +${qdiiPrem.toFixed(2)}%${qdiiPrem >= 8 ? '（触发≥8%禁买护栏）' : ''}</span>`);

      const pCol = s => s >= 65 ? '#dc2626' : (s >= 48 ? '#d97706' : '#16a34a');
      document.getElementById('verdictBody').innerHTML = `
        <div class="verdict-grid">
          <div class="score-dial">
            <div class="small muted" style="font-weight:700">综合诊断评分</div>
            <div class="score-num" style="color:${dialCol}">${adjTotal}</div>
            <div class="verdict-tag ${verdictCls}">${esc(verdictLabel)}</div>
            <div class="small muted" style="margin-top:6px">大师投票：${recCnt}推 / ${holdCnt}观望 / ${noCnt}不推</div>
          </div>
          <div>
            <div class="pillar-row">
              <div class="pillar"><div class="pl">📈 趋势与相对强度 (30%)</div><div class="pv" style="color:${pCol(trendScore)}">${trendScore}</div><div class="pbar"><i style="width:${trendScore}%;background:${pCol(trendScore)}"></i></div></div>
              <div class="pillar"><div class="pl">⚡ 技术指标与量能 (25%)</div><div class="pv" style="color:${pCol(techScore)}">${techScore}</div><div class="pbar"><i style="width:${techScore}%;background:${pCol(techScore)}"></i></div></div>
              <div class="pillar"><div class="pl">${isEtf ? '📦 ETF质地与波动 (25%)' : '🏦 基本面与估值 (25%)'}</div><div class="pv" style="color:${pCol(fundScore)}">${fundScore}</div><div class="pbar"><i style="width:${fundScore}%;background:${pCol(fundScore)}"></i></div></div>
              <div class="pillar"><div class="pl">🏛️ 6大师共识分 (20%)</div><div class="pv" style="color:${pCol(mastersScore)}">${mastersScore}</div><div class="pbar"><i style="width:${mastersScore}%;background:${pCol(mastersScore)}"></i></div></div>
            </div>
            <div class="risk-pills">${pills.join('')}</div>
          </div>
        </div>`;

      // Render 2: Short / Medium / Med-Long / Long Probabilities
      document.getElementById('probGrid').innerHTML = probs.map(p => `
        <div class="prob-card">
          <div class="prob-head">
            <div class="prob-h-title">${esc(p.label)}</div>
            <span class="prob-h-time">${esc(p.timeTag)}</span>
          </div>
          <div class="prob-nums">
            <div><span class="small muted">上涨概率 </span><span class="p-up">${p.upPct.toFixed(1)}%</span></div>
            <div><span class="small muted">下跌 </span><span class="p-dn">${p.dnPct.toFixed(1)}%</span></div>
          </div>
          <div class="dual-bar" title="上涨 ${p.upPct}% vs 下跌 ${p.dnPct}%">
            <div class="dual-up" style="width:${p.upPct}%"></div>
            <div class="dual-dn" style="width:${p.dnPct}%"></div>
          </div>
          <div class="prob-meta">
            <div><strong>历史相似区间(25%–75%)：</strong><span class="${p.q50 >= 0 ? 'up' : 'down'}">${sfmt(p.q25, 1, '%')} ~ ${sfmt(p.q75, 1, '%')}</span>（中位 ${sfmt(p.q50, 1, '%')}）</div>
            <div><strong>相似状态样本：</strong>${p.nSamp} 个历史交易日${p.empWinPct !== null ? `（纯经验胜率 ${p.empWinPct}%）` : ''}</div>
            <div style="margin-top:2px;opacity:.9">${esc(p.driverHint)}</div>
          </div>
        </div>`).join('');

      // Render 3: 6 Masters Committee
      document.getElementById('mastersMeta').textContent = `委员会投票：${recCnt} 位推荐 · ${holdCnt} 位观望 · ${noCnt} 位不推荐 · 均分 ${mastersScore}/100`;
      document.getElementById('mastersConsensusBar').innerHTML = `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:8px 12px;border-radius:10px;background:rgba(148,163,184,.08);font-size:12.5px">
        <strong>投委会结论：</strong>
        <span>${recCnt >= 4 ? '🔴 多数大师形成看多共识，具备较高配置胜率。' : (noCnt >= 4 ? '🟢 多数大师提示回避，建议严格遵守风控纪律。' : '⚪ 大师观点存在分歧（价值/趋势/波动风格不一），建议轻仓观察或等待信号统一。')}</span>
      </div>`;
      document.getElementById('mastersGrid').innerHTML = masters.map(m => `
        <div class="m-card">
          <div class="m-top">
            <div><div class="m-name">${m.icon} ${esc(m.name)}</div><div class="m-style">${esc(m.style)}</div></div>
            <span class="badge ${m.cls}">${m.verdict === '推荐' ? '✅ 推荐' : (m.verdict === '观望' ? '⏸️ 观望' : '❌ 不推')} · ${m.score}分</span>
          </div>
          <div class="m-reason">${esc(m.reason)}</div>
        </div>`).join('');

      // Render 4: Full Live Data & Indicators Matrix
      const capYi = quote.mktCap ? (quote.mktCap / 1e8).toFixed(1) + ' 亿' : '—';
      const indItems = [
        { k: '最新价 / 今日涨跌', v: `¥${c.toFixed(dP)} (${sfmt(quote.chgPct, 2, '%')})`, s: `换手率 ${fmt(quote.turn, 2, '%')} · 量比 ${fmt(quote.volRatio ?? ind.vrNow, 2)}`, cls: (quote.chgPct ?? 0) >= 0 ? 'up' : 'down' },
        { k: isEtf ? 'ETF 规模 (参考)' : '总市值 / 行业', v: capYi, s: quote.sector || (isEtf ? '场内指数/商品/债券ETF' : 'A股主板/双创') },
        ...(isEtf ? [
          { k: '近1年夏普比 Sharpe', v: fmt(ind.sharpe250, 2), s: `60D 年化波动 ${fmt(ind.annVol60, 1, '%')}`, cls: ind.sharpe250 >= 0.8 ? 'up' : (ind.sharpe250 < 0 ? 'down' : '') },
          { k: '相对沪深300 Beta', v: ind.beta60 !== null ? ind.beta60.toFixed(2) : '—', s: `60D 相对超额 RS ${sfmt(ind.rs60, 1, '%')}` },
        ] : [
          { k: '估值 PE(TTM) / PB', v: `${fmt(quote.peTtm, 1, 'x')} / ${fmt(quote.pb, 2, 'x')}`, s: (quote.peTtm > 0 && quote.pb > 0) ? `格雷厄姆数 PE×PB = ${(quote.peTtm * quote.pb).toFixed(1)}` : '估值参考' },
          { k: '盈利能力 ROE / 毛利', v: `${fmt(quote.roe, 1, '%')} / ${fmt(quote.grossMargin, 1, '%')}`, s: `净利率 ${fmt(quote.netMargin, 1, '%')}` },
          { k: '成长性 净利/营收同比', v: `${sfmt(quote.npYoY, 1, '%')} / ${sfmt(quote.revYoY, 1, '%')}`, s: '最新财报同比增速', cls: (quote.npYoY ?? 0) >= 0 ? 'up' : 'down' },
        ]),
        { k: '均线结构 MA20 / MA60', v: `¥${fmt(ind.ma20[N - 1], dP)} / ¥${fmt(ind.ma60[N - 1], dP)}`, s: `年线 MA250 ¥${fmt(ind.ma250[N - 1], dP)}` },
        { k: 'MACD (12,26,9)', v: ind.dif[N - 1] > ind.dea[N - 1] ? '多头 (DIF>DEA)' : '空头 (DIF<DEA)', s: `DIF ${ind.dif[N - 1].toFixed(2)} · DEA ${ind.dea[N - 1].toFixed(2)}`, cls: ind.dif[N - 1] > ind.dea[N - 1] ? 'up' : 'down' },
        { k: 'KDJ (9,3,3) & RSI14', v: `K=${ind.K[N - 1].toFixed(1)} D=${ind.D[N - 1].toFixed(1)}`, s: `RSI(14)=${fmt(ind.rsi14[N - 1], 1)} · 布林%B=${fmt((ind.bbPctB[N - 1] ?? 0.5) * 100, 0, '%')}` },
        { k: '区间涨幅 20D / 60D', v: `${sfmt(ind.ret20, 1, '%')} / ${sfmt(ind.ret60, 1, '%')}`, s: `近1年(250D) ${sfmt(ind.ret250, 1, '%')}`, cls: (ind.ret60 ?? 0) >= 0 ? 'up' : 'down' },
        { k: '风险回撤与 52 周位置', v: `MaxDD ${fmt(ind.maxDD250, 1, '%')}`, s: `52周分位 ${ind.pos52w.toFixed(0)}% (¥${ind.lo52.toFixed(dP)}~¥${ind.hi52.toFixed(dP)})` },
      ];
      document.getElementById('indMeta').textContent = `实时行情 + 520 日前复权多周期量化指标 · 相对基准：沪深300`;
      document.getElementById('indGrid').innerHTML = indItems.map(it => `<div class="ind-item"><div class="ind-k">${esc(it.k)}</div><div class="ind-v ${it.cls || ''}">${esc(it.v)}</div><div class="ind-s">${esc(it.s)}</div></div>`).join('');

      // Render 5: Embedded K-Line
      document.querySelectorAll('#diagKlineCtrl [data-klt]').forEach(b => b.classList.toggle('on', Number(b.dataset.klt) === 101));
      renderEmbeddedKline(dailyBars, ind);

      // Render 6: Zero-API Prompt Export
      const promptLines = [
        `请作为资深 A 股投资总监，结合以下实时数据对【${target.tsCode} ${quote.name}（${isEtf ? 'ETF' : '个股'}）】给出深度复核建议（是否推荐、买点/止损位与核心风险）：`,
        `- 实时行情(${lastBar.date})：现价 ¥${c.toFixed(dP)} (${sfmt(quote.chgPct, 2, '%')})，换手 ${fmt(quote.turn, 2, '%')}，量比 ${fmt(quote.volRatio ?? ind.vrNow, 2)}，${isEtf ? '规模' : '总市值'} ${capYi}`,
        isEtf
          ? `- ETF特征：60D年化波动 ${fmt(ind.annVol60, 1, '%')}，近1年夏普 ${fmt(ind.sharpe250, 2)}，最大回撤 ${fmt(ind.maxDD250, 1, '%')}，相对沪深300 β=${fmt(ind.beta60, 2)}，60D超额RS ${sfmt(ind.rs60, 1, '%')}`
          : `- 基本面：行业 ${quote.sector || '—'}，PE(TTM) ${fmt(quote.peTtm, 1)}x，PB ${fmt(quote.pb, 2)}x，ROE ${fmt(quote.roe, 1, '%')}，毛利率 ${fmt(quote.grossMargin, 1, '%')}，净利同比 ${sfmt(quote.npYoY, 1, '%')}，营收同比 ${sfmt(quote.revYoY, 1, '%')}`,
        `- 技术面：MA20=${fmt(ind.ma20[N - 1], dP)}，MA60=${fmt(ind.ma60[N - 1], dP)}，MACD ${ind.dif[N - 1] > ind.dea[N - 1] ? '多头' : '空头'}，KDJ(${ind.K[N - 1].toFixed(1)}/${ind.D[N - 1].toFixed(1)})，RSI14=${fmt(ind.rsi14[N - 1], 1)}，52周分位 ${ind.pos52w.toFixed(0)}%`,
        `- 综合量化评分：${adjTotal}/100（${verdictLabel}）；6大师投票：${recCnt}推/${holdCnt}观望/${noCnt}不推（${masters.map(m => `${m.name}:${m.verdict}${m.score}`).join('，')}）`,
        `- 统计概率测算：${probs.map(p => `${p.label}(${p.timeTag}) 涨${p.upPct}%/跌${p.dnPct}%`).join('；')}`,
        `请严格遵守 A 股 100 股整手、T+1、无杠杆与硬止损纪律，输出：1) 明确推荐/观望/回避结论；2) 关键支撑/阻力与止损价；3) 最容易被忽视的 2 个证伪风险。`,
      ];
      document.getElementById('diagPromptArea').value = promptLines.join('\n');

      status.style.display = 'none';
      results.style.display = 'block';
    } catch (err) {
      status.innerHTML = `<div class="card"><div class="card-b" style="color:#dc2626;font-weight:700">❌ 诊断加载失败：${esc(err && err.message || err)}（请检查代码拼写或网络后重试）</div></div>`;
    }
  }

  // ---------------- Period Switcher for Embedded K-Line ----------------
  document.querySelectorAll('#diagKlineCtrl [data-klt]').forEach(btn => {
    btn.addEventListener('click', async () => {
      if (!CUR_ITEM) return;
      const klt = Number(btn.dataset.klt || 101);
      CUR_KLT = klt;
      document.querySelectorAll('#diagKlineCtrl [data-klt]').forEach(b => b.classList.toggle('on', Number(b.dataset.klt) === klt));
      if (klt === 101) {
        renderEmbeddedKline(CUR_ITEM.dailyBars, CUR_ITEM.ind);
        return;
      }
      document.getElementById('diagKlineStage').innerHTML = '<div style="padding:40px;text-align:center;color:#64748b">⏳ 正在切换周期并重算指标触发圈…</div>';
      try {
        const bars = await fetchKline(CUR_ITEM.secid, klt, 120);
        const ind = computeFullIndicators(bars, []);
        renderEmbeddedKline(bars, ind);
      } catch (e) {
        document.getElementById('diagKlineStage').innerHTML = `<div style="padding:32px;text-align:center;color:#dc2626">❌ 切换周期失败：${esc(e && e.message || e)}</div>`;
      }
    });
  });

  // ---------------- Search Input + Autocomplete + URL Param ----------------
  const input = document.getElementById('diagInput');
  const pop = document.getElementById('diagSuggest');
  let debTimer = null;

  input.addEventListener('input', () => {
    clearTimeout(debTimer);
    const val = input.value.trim();
    if (!val) { pop.classList.remove('open'); return; }
    debTimer = setTimeout(async () => {
      try {
        const list = await searchSuggest(val);
        if (!list.length) { pop.classList.remove('open'); return; }
        pop.innerHTML = list.map(x => `<div class="sug-item" data-code="${esc(x.tsCode)}">
          <span><strong>${esc(x.tsCode)}</strong> ${esc(x.name)}</span>
          <span class="badge ${x.isEtf ? 'b-info' : 'b-neu'}">${esc(x.typeName || (x.isEtf ? 'ETF' : 'A股'))}</span>
        </div>`).join('');
        pop.classList.add('open');
      } catch (_) { pop.classList.remove('open'); }
    }, 220);
  });

  pop.addEventListener('click', e => {
    const it = e.target.closest('.sug-item');
    if (!it) return;
    pop.classList.remove('open');
    runDiagnosis(it.dataset.code);
  });
  document.addEventListener('click', e => { if (!e.target.closest('.search-box')) pop.classList.remove('open'); });
  input.addEventListener('keydown', e => {
    if (e.key === 'Enter') { pop.classList.remove('open'); runDiagnosis(input.value.split(/\s+/)[0]); }
  });
  document.getElementById('diagGoBtn').addEventListener('click', () => {
    pop.classList.remove('open');
    runDiagnosis(input.value.split(/\s+/)[0]);
  });
  document.querySelectorAll('#diagQuickChips [data-q]').forEach(b => b.addEventListener('click', () => runDiagnosis(b.dataset.q)));

  document.getElementById('diagCopyPromptBtn').addEventListener('click', () => {
    const txt = document.getElementById('diagPromptArea').value;
    navigator.clipboard.writeText(txt).then(() => {
      const t = document.getElementById('diagCopyToast');
      t.textContent = '✅ 已复制！直接粘贴到 DeepSeek / Gemini / Claude 即可';
      setTimeout(() => { t.textContent = ''; }, 3000);
    }).catch(() => {});
  });

  // Auto-run from ?code=... or default to active core ETF 512890.SH for instant visual demo
  const urlCode = new URLSearchParams(window.location.search).get('code');
  runDiagnosis(urlCode || '512890.SH');
})();
