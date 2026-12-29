/* Interactive A-Share Screener K-Line & Indicator Trigger Circle Annotation Modal
 *
 * Clicking any stock row in Tab 5 (`日线榜` or `盘中榜`) fetches real 前复权 OHLCV K-lines
 * live via EastMoney JSONP (zero CORS, supports Daily 101 / 15m 15 / 1H 60 / Weekly 102)
 * with Tencent fqkline fallback, computes exact MA5/10/20/60, Volume Ratio, MACD(12,26,9),
 * KDJ(9,3,3) & Divergence, and draws glowing CIRCLES directly on the candlesticks, volume,
 * MACD, and KDJ panes showing EXACTLY where each indicator triggered the recommendation!
 */
(function () {
  'use strict';

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const MODAL_CSS = `
    .skl-ov{position:fixed;inset:0;background:rgba(15,23,42,.64);z-index:9998;display:none;align-items:center;justify-content:center;padding:12px;backdrop-filter:blur(4px)}
    .skl-ov.open{display:flex}
    .skl-box{width:min(1040px,97vw);max-height:93vh;overflow:auto;background:#fff;color:#0f172a;border-radius:16px;padding:16px 18px 18px;box-shadow:0 24px 64px rgba(15,23,42,.38);border:1px solid #e2e8f0}
    html.cn-dark .skl-box{background:#0f172a;color:#e2e8f0;border-color:#334155}
    .skl-top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;margin-bottom:10px}
    .skl-title{margin:0;font-size:17.5px;font-weight:800;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
    .skl-sub{font-size:12px;color:#64748b;margin-top:3px}
    html.cn-dark .skl-sub{color:#94a3b8}
    .skl-ctrl{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
    .skl-btn{border:1px solid #cbd5e1;background:#fff;color:#334155;border-radius:8px;padding:4px 10px;font-size:12px;font-weight:700;cursor:pointer}
    .skl-btn.on{background:#dc2626;color:#fff;border-color:#dc2626}
    .skl-btn:hover:not(.on){border-color:#2563eb;color:#1d4ed8}
    html.cn-dark .skl-btn{background:#1e293b;color:#e2e8f0;border-color:#334155}
    html.cn-dark .skl-btn.on{background:#dc2626;color:#fff;border-color:#dc2626}
    .skl-reasons{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px;margin-bottom:10px}
    .skl-rcard{padding:8px 10px;border-radius:10px;border:1px solid #e2e8f0;background:#f8fafc;font-size:11.5px;line-height:1.45}
    html.cn-dark .skl-rcard{background:#111827;border-color:#263245;color:#e2e8f0}
    .skl-dot{display:inline-block;width:10px;height:10px;border-radius:50%;border:2px solid currentColor;margin-right:5px;vertical-align:-1px}
    .skl-stage{position:relative;border:1px solid #e2e8f0;border-radius:12px;background:#ffffff;overflow:hidden}
    html.cn-dark .skl-stage{background:#0b1120;border-color:#1f2937}
    .skl-hover{position:absolute;top:8px;left:12px;pointer-events:none;font-size:11px;font-variant-numeric:tabular-nums;background:rgba(255,255,255,.92);color:#0f172a;padding:4px 9px;border-radius:8px;border:1px solid #cbd5e1;box-shadow:0 2px 8px rgba(15,23,42,.08);z-index:2;display:none}
    html.cn-dark .skl-hover{background:rgba(15,23,42,.92);color:#f1f5f9;border-color:#334155}
    .skl-legend{display:flex;gap:12px;flex-wrap:wrap;font-size:11px;color:#64748b;margin:8px 0 0;align-items:center}
    html.cn-dark .skl-legend{color:#94a3b8}
    #scrRankingWrap tbody tr, #scrIntradayWrap tbody tr{cursor:pointer;transition:background .12s}
    #scrRankingWrap tbody tr:hover td, #scrIntradayWrap tbody tr:hover td{background:rgba(220,38,38,.07)!important}
    @keyframes sklPulse{0%,100%{opacity:1}50%{opacity:.42}}
    .skl-pulse{animation:sklPulse 1.6s ease-in-out infinite}
  `;
  const st = document.createElement('style');
  st.textContent = MODAL_CSS;
  document.head.appendChild(st);

  let CUR_META = null;
  let CUR_KLT = 101;
  let CB_SEQ = 0;

  function toEmSecid(tsCode) {
    const s = String(tsCode || '').trim().toUpperCase();
    const parts = s.split('.');
    if (parts.length !== 2) return null;
    const code = parts[0], exch = parts[1];
    const mkt = exch === 'SH' ? '1' : '0';
    return mkt + '.' + code;
  }

  function fetchEmKlineJsonp(tsCode, klt, lmt = 90) {
    return new Promise((resolve, reject) => {
      const secid = toEmSecid(tsCode);
      if (!secid) { reject(new Error('无效股票代码: ' + tsCode)); return; }
      const cbName = '__sklEmCb_' + (++CB_SEQ) + '_' + Date.now();
      const url = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
        + '?cb=' + cbName
        + '&secid=' + encodeURIComponent(secid)
        + '&fields1=f1,f2,f3,f4,f5,f6'
        + '&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61'
        + '&klt=' + klt + '&fqt=1&end=20500101&lmt=' + lmt;
      const sc = document.createElement('script');
      sc.async = true;
      sc.src = url;
      let settled = false;
      const cleanup = () => {
        try { delete window[cbName]; } catch (_) { window[cbName] = undefined; }
        if (sc.parentNode) sc.parentNode.removeChild(sc);
      };
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(new Error('东财K线接口超时'));
      }, 7000);
      window[cbName] = (resp) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        cleanup();
        const kl = resp && resp.data && resp.data.klines;
        if (!Array.isArray(kl) || kl.length < 10) {
          reject(new Error('K线数据不足'));
          return;
        }
        const bars = kl.map(line => {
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
        resolve(bars);
      };
      sc.onerror = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        cleanup();
        reject(new Error('东财K线脚本加载失败'));
      };
      document.head.appendChild(sc);
    });
  }

  function fetchTxDailyFallback(tsCode, lmt = 90) {
    return new Promise((resolve, reject) => {
      const s = String(tsCode || '').trim().toUpperCase();
      const [code, exch] = s.split('.');
      const sym = (exch === 'SH' ? 'sh' : (exch === 'BJ' ? 'bj' : 'sz')) + code;
      const varName = '__sklTx_' + (++CB_SEQ);
      const sc = document.createElement('script');
      sc.async = true;
      sc.src = `https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=${sym},day,,,${lmt},qfq&_var=${varName}`;
      const timer = setTimeout(() => { if (sc.parentNode) sc.parentNode.removeChild(sc); reject(new Error('腾讯K线超时')); }, 6000);
      sc.onload = () => {
        clearTimeout(timer);
        const raw = window[varName];
        if (sc.parentNode) sc.parentNode.removeChild(sc);
        const node = raw && raw.data && raw.data[sym];
        const arr = (node && (node.qfqday || node.day)) || [];
        if (!arr.length) { reject(new Error('无腾讯K线')); return; }
        let prev = null;
        const bars = arr.map(b => {
          const o = Number(b[1]), c = Number(b[2]), h = Number(b[3]), l = Number(b[4]), vol = Number(b[5]) || 0;
          const chgPct = prev ? ((c / prev - 1) * 100) : 0;
          prev = c;
          return { date: String(b[0]), o, c, h, l, vol, amt: 0, chgPct, turn: null };
        });
        resolve(bars);
      };
      sc.onerror = () => { clearTimeout(timer); if (sc.parentNode) sc.parentNode.removeChild(sc); reject(new Error('腾讯K线失败')); };
      document.head.appendChild(sc);
    });
  }

  // ---------------- Technical Indicators (MA / MACD / KDJ / Volume / Divergence) ----------------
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
    for (let i = 0; i < arr.length; i++) {
      out.push(i === 0 ? arr[0] : (arr[i] * k + out[i - 1] * (1 - k)));
    }
    return out;
  }
  function computeIndicators(bars) {
    const closes = bars.map(b => b.c);
    const vols = bars.map(b => b.vol);
    const ma5 = calcSMA(closes, 5);
    const ma10 = calcSMA(closes, 10);
    const ma20 = calcSMA(closes, 20);
    const ma60 = calcSMA(closes, 60);
    const vma5 = calcSMA(vols, 5);

    // MACD (12, 26, 9)
    const ema12 = calcEMA(closes, 12);
    const ema26 = calcEMA(closes, 26);
    const dif = ema12.map((v, i) => v - ema26[i]);
    const dea = calcEMA(dif, 9);
    const hist = dif.map((v, i) => (v - dea[i]) * 2);

    // KDJ (9, 3, 3)
    const K = [], D = [], J = [];
    for (let i = 0; i < bars.length; i++) {
      const lo = Math.max(0, i - 8);
      let minL = Infinity, maxH = -Infinity;
      for (let j = lo; j <= i; j++) {
        if (bars[j].l < minL) minL = bars[j].l;
        if (bars[j].h > maxH) maxH = bars[j].h;
      }
      const rsv = (maxH - minL) > 1e-8 ? ((bars[i].c - minL) / (maxH - minL)) * 100 : 50;
      const k = i === 0 ? 50 : (2 / 3) * K[i - 1] + (1 / 3) * rsv;
      const d = i === 0 ? 50 : (2 / 3) * D[i - 1] + (1 / 3) * k;
      K.push(k); D.push(d); J.push(3 * k - 2 * d);
    }

    // Detect exact trigger bars in recent window (last 25 bars) to circle!
    const N = bars.length;
    const scanStart = Math.max(2, N - 26);
    const signals = [];

    // 1. Latest MACD Golden Cross (DIF crosses above DEA)
    let macdGx = -1;
    for (let i = N - 1; i >= scanStart; i--) {
      if (dif[i] >= dea[i] && dif[i - 1] < dea[i - 1]) { macdGx = i; break; }
    }
    if (macdGx >= 0) {
      signals.push({
        type: 'macd_gx', idx: macdGx, pane: 'macd', color: '#f59e0b',
        label: 'MACD金叉',
        detail: `DIF(${dif[macdGx].toFixed(2)}) 上穿 DEA(${dea[macdGx].toFixed(2)})`,
      });
    } else if (dif[N - 1] > dea[N - 1]) {
      signals.push({
        type: 'macd_bull', idx: N - 1, pane: 'macd', color: '#f59e0b',
        label: 'MACD多头延续',
        detail: `当前 DIF(${dif[N - 1].toFixed(2)}) > DEA(${dea[N - 1].toFixed(2)}) 红柱扩张`,
      });
    }

    // 2. Latest KDJ Golden Cross (K crosses above D)
    let kdjGx = -1;
    for (let i = N - 1; i >= scanStart; i--) {
      if (K[i] >= D[i] && K[i - 1] < D[i - 1]) { kdjGx = i; break; }
    }
    if (kdjGx >= 0) {
      signals.push({
        type: 'kdj_gx', idx: kdjGx, pane: 'kdj', color: '#8b5cf6',
        label: 'KDJ金叉',
        detail: `K(${K[kdjGx].toFixed(1)}) 上穿 D(${D[kdjGx].toFixed(1)})`,
      });
    }

    // 3. Volume Breakout / MA20 Breakout bar (recent 15 bars)
    let breakIdx = -1;
    for (let i = N - 1; i >= Math.max(20, N - 16); i--) {
      const vr = (vma5[i - 1] && vma5[i - 1] > 0) ? (vols[i] / vma5[i - 1]) : 1;
      const brokeMa20 = ma20[i] && bars[i].c > ma20[i] && (bars[i - 1].c <= (ma20[i - 1] || Infinity) || bars[i].chgPct >= 4.5);
      if (vr >= 1.5 && bars[i].c >= bars[i].o && brokeMa20) { breakIdx = i; break; }
    }
    if (breakIdx < 0) {
      // Fallback: strongest recent volume surge green/up candle
      let bestScore = 0;
      for (let i = Math.max(5, N - 12); i < N; i++) {
        const vr = (vma5[i - 1] && vma5[i - 1] > 0) ? (vols[i] / vma5[i - 1]) : 1;
        if (bars[i].c >= bars[i].o && vr >= 1.45 && vr > bestScore) { bestScore = vr; breakIdx = i; }
      }
    }
    if (breakIdx >= 0) {
      const vr = (vma5[breakIdx - 1] && vma5[breakIdx - 1] > 0) ? (vols[breakIdx] / vma5[breakIdx - 1]) : 1;
      signals.push({
        type: 'vol_break', idx: breakIdx, pane: 'vol', color: '#dc2626',
        label: `放量起爆 ${vr.toFixed(1)}x`,
        detail: `成交量达5均量 ${vr.toFixed(2)} 倍${ma20[breakIdx] && bars[breakIdx].c > ma20[breakIdx] ? '，站稳 MA20 上方' : ''}${bars[breakIdx].turn !== null ? '，换手 ' + bars[breakIdx].turn.toFixed(2) + '%' : ''}`,
      });
    }

    // 4. Bottom Divergence check (Price lower low + MACD DIF higher low in last 35 bars)
    let divPair = null;
    if (N >= 35) {
      const winAStart = Math.max(5, N - 35), winAMid = N - 16;
      let idx1 = winAStart, idx2 = winAMid;
      for (let i = winAStart; i < winAMid; i++) if (bars[i].l < bars[idx1].l) idx1 = i;
      for (let i = winAMid; i < N - 1; i++) if (bars[i].l < bars[idx2].l) idx2 = i;
      if (bars[idx2].l < bars[idx1].l * 0.995 && dif[idx2] > dif[idx1] + 0.02) {
        divPair = { i1: idx1, i2: idx2, kind: '底背离' };
        signals.push({
          type: 'div_bot', idx: idx2, pane: 'macd', color: '#06b6d4',
          label: 'MACD底背离',
          detail: `股价创新低(¥${bars[idx2].l.toFixed(2)})但 DIF 抬升(${dif[idx1].toFixed(2)}→${dif[idx2].toFixed(2)})`,
        });
      }
    }

    // 5. Latest bar current recommendation anchor
    const last = bars[N - 1];
    const maBull = ma5[N - 1] && ma10[N - 1] && ma20[N - 1] && ma5[N - 1] >= ma10[N - 1] && ma10[N - 1] >= ma20[N - 1];
    signals.push({
      type: 'rec_now', idx: N - 1, pane: 'main', color: '#ef4444',
      label: maBull ? '均线多头·推荐位' : '当前推荐信号点',
      detail: `最新收 ¥${last.c.toFixed(2)} (${last.chgPct >= 0 ? '+' : ''}${last.chgPct.toFixed(2)}%)${ma20[N - 1] ? ` · 距MA20 ${((last.c / ma20[N - 1] - 1) * 100).toFixed(1)}%` : ''}`,
    });

    return { ma5, ma10, ma20, ma60, vma5, dif, dea, hist, K, D, J, signals, divPair };
  }

  function renderChart(bars, ind, meta) {
    // Display last 65 bars for crystal-clear candlesticks & circles
    const SHOW = Math.min(65, bars.length);
    const off = bars.length - SHOW;
    const vb = bars.slice(off);
    const sl = a => a.slice(off);
    const ma5 = sl(ind.ma5), ma10 = sl(ind.ma10), ma20 = sl(ind.ma20), ma60 = sl(ind.ma60), vma5 = sl(ind.vma5);
    const dif = sl(ind.dif), dea = sl(ind.dea), hist = sl(ind.hist), K = sl(ind.K), D = sl(ind.D), J = sl(ind.J);
    const isDark = document.documentElement.classList.contains('cn-dark');
    const gridCol = isDark ? '#1e293b' : '#eef2f6';
    const txtCol = isDark ? '#94a3b8' : '#64748b';
    const upCol = '#dc2626', dnCol = '#16a34a';

    const W = 980, pl = 56, pr = 18;
    const mainTop = 18, mainH = 235;
    const volTop = mainTop + mainH + 22, volH = 68;
    const macdTop = volTop + volH + 24, macdH = 82;
    const kdjTop = macdTop + macdH + 24, kdjH = 78;
    const H = kdjTop + kdjH + 24;
    const pw = W - pl - pr;
    const step = pw / SHOW;
    const cw = Math.max(3, Math.min(10, step * 0.66));
    const xOf = i => pl + (i + 0.5) * step;

    // Scales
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

    const yK = v => kdjTop + kdjH - (Math.max(-10, Math.min(110, v)) + 10) / 120 * kdjH;

    let g = '';
    // Pane labels & gridlines
    for (let k = 0; k <= 4; k++) {
      const pv = pMin + (pMax - pMin) * (k / 4), y = yP(pv);
      g += `<line x1="${pl}" y1="${y.toFixed(1)}" x2="${W - pr}" y2="${y.toFixed(1)}" stroke="${gridCol}"/>`;
      g += `<text x="${pl - 6}" y="${(y + 3.5).toFixed(1)}" text-anchor="end" font-size="10" fill="${txtCol}">${pv.toFixed(2)}</text>`;
    }
    g += `<line x1="${pl}" y1="${volTop}" x2="${W - pr}" y2="${volTop}" stroke="${gridCol}"/>`;
    g += `<text x="${pl + 4}" y="${volTop - 5}" font-size="10.5" font-weight="700" fill="${txtCol}">成交量 VOL &amp; 5日均量线</text>`;
    g += `<line x1="${pl}" y1="${macdTop}" x2="${W - pr}" y2="${macdTop}" stroke="${gridCol}"/>`;
    g += `<line x1="${pl}" y1="${yM(0).toFixed(1)}" x2="${W - pr}" y2="${yM(0).toFixed(1)}" stroke="${gridCol}" stroke-dasharray="3 3"/>`;
    g += `<text x="${pl + 4}" y="${macdTop - 5}" font-size="10.5" font-weight="700" fill="${txtCol}">MACD (12, 26, 9) · DIF(橙) / DEA(蓝)</text>`;
    g += `<line x1="${pl}" y1="${kdjTop}" x2="${W - pr}" y2="${kdjTop}" stroke="${gridCol}"/>`;
    g += `<line x1="${pl}" y1="${yK(80).toFixed(1)}" x2="${W - pr}" y2="${yK(80).toFixed(1)}" stroke="${gridCol}" stroke-dasharray="3 3"/>`;
    g += `<line x1="${pl}" y1="${yK(20).toFixed(1)}" x2="${W - pr}" y2="${yK(20).toFixed(1)}" stroke="${gridCol}" stroke-dasharray="3 3"/>`;
    g += `<text x="${pl + 4}" y="${kdjTop - 5}" font-size="10.5" font-weight="700" fill="${txtCol}">KDJ (9, 3, 3) · K(橙) / D(蓝) / J(紫)</text>`;
    g += `<text x="${pl - 6}" y="${(yK(80) + 3).toFixed(1)}" text-anchor="end" font-size="9.5" fill="${txtCol}">80</text>`;
    g += `<text x="${pl - 6}" y="${(yK(20) + 3).toFixed(1)}" text-anchor="end" font-size="9.5" fill="${txtCol}">20</text>`;

    // Date ticks along bottom
    const dtStep = Math.max(1, Math.floor(SHOW / 7));
    for (let i = 0; i < SHOW; i += dtStep) {
      const lbl = vb[i].date.length > 10 ? vb[i].date.slice(5, 16) : vb[i].date.slice(5);
      g += `<text x="${xOf(i).toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="10" fill="${txtCol}">${esc(lbl)}</text>`;
    }

    // Candlesticks + Volume + MACD histogram
    for (let i = 0; i < SHOW; i++) {
      const b = vb[i], x = xOf(i), isUp = b.c >= b.o, col = isUp ? upCol : dnCol;
      const yo = yP(b.o), yc = yP(b.c), yh = yP(b.h), yl = yP(b.l);
      g += `<line x1="${x.toFixed(1)}" y1="${yh.toFixed(1)}" x2="${x.toFixed(1)}" y2="${yl.toFixed(1)}" stroke="${col}" stroke-width="1.2"/>`;
      const top = Math.min(yo, yc), bh = Math.max(1.4, Math.abs(yc - yo));
      g += `<rect x="${(x - cw / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${cw.toFixed(1)}" height="${bh.toFixed(1)}" fill="${col}" rx="0.6"/>`;

      // Volume bar
      const yv = yV(b.vol);
      g += `<rect x="${(x - cw / 2).toFixed(1)}" y="${yv.toFixed(1)}" width="${cw.toFixed(1)}" height="${Math.max(1, volTop + volH - yv).toFixed(1)}" fill="${col}" opacity="0.72"/>`;

      // MACD histogram
      const hv = hist[i], y0 = yM(0), yhM = yM(hv);
      g += `<rect x="${(x - cw * 0.36).toFixed(1)}" y="${Math.min(y0, yhM).toFixed(1)}" width="${(cw * 0.72).toFixed(1)}" height="${Math.max(1, Math.abs(yhM - y0)).toFixed(1)}" fill="${hv >= 0 ? upCol : dnCol}" opacity="0.65"/>`;
    }

    // Line helper
    const poly = (arr, yFn, col, sw = 1.35) => {
      let d = '';
      for (let i = 0; i < arr.length; i++) {
        if (arr[i] === null || !isFinite(arr[i])) continue;
        d += (d ? 'L' : 'M') + xOf(i).toFixed(1) + ',' + yFn(arr[i]).toFixed(1) + ' ';
      }
      return d ? `<path d="${d}" fill="none" stroke="${col}" stroke-width="${sw}"/>` : '';
    };
    g += poly(ma5, yP, '#f59e0b', 1.25);
    g += poly(ma10, yP, '#3b82f6', 1.25);
    g += poly(ma20, yP, '#a855f7', 1.45);
    g += poly(ma60, yP, '#10b981', 1.2);
    g += poly(vma5, yV, '#f59e0b', 1.2);
    g += poly(dif, yM, '#f59e0b', 1.45);
    g += poly(dea, yM, '#3b82f6', 1.35);
    g += poly(K, yK, '#f59e0b', 1.35);
    g += poly(D, yK, '#3b82f6', 1.3);
    g += poly(J, yK, '#a855f7', 1.25);

    // Draw Divergence Trendline if detected
    if (ind.divPair && ind.divPair.i1 >= off && ind.divPair.i2 >= off) {
      const i1 = ind.divPair.i1 - off, i2 = ind.divPair.i2 - off;
      g += `<line x1="${xOf(i1).toFixed(1)}" y1="${yP(vb[i1].l).toFixed(1)}" x2="${xOf(i2).toFixed(1)}" y2="${yP(vb[i2].l).toFixed(1)}" stroke="#06b6d4" stroke-width="2" stroke-dasharray="4 3"/>`;
      g += `<line x1="${xOf(i1).toFixed(1)}" y1="${yM(dif[i1]).toFixed(1)}" x2="${xOf(i2).toFixed(1)}" y2="${yM(dif[i2]).toFixed(1)}" stroke="#06b6d4" stroke-width="2" stroke-dasharray="4 3"/>`;
    }

    // ---------------- DRAW GLOWING INDICATOR TRIGGER CIRCLES! ----------------
    const placedMainTags = [];
    ind.signals.forEach((sig) => {
      const li = sig.idx - off;
      if (li < 0 || li >= SHOW) return;
      const cx = xOf(li);
      const b = vb[li];
      const cyMain = yP((b.h + b.l) / 2);

      // 1. Circle on the Candlestick main pane (highlighting WHERE on price the signal fired!)
      const rMain = sig.type === 'rec_now' ? 16 : 14;
      const pulseCls = sig.type === 'rec_now' ? ' class="skl-pulse"' : '';
      g += `<circle cx="${cx.toFixed(1)}" cy="${cyMain.toFixed(1)}" r="${rMain}" fill="${sig.color}" fill-opacity="0.14" stroke="${sig.color}" stroke-width="2.3" stroke-dasharray="${sig.type === 'rec_now' ? '' : '4 2.5'}"${pulseCls}/>`;
      if (sig.type === 'rec_now') {
        g += `<circle cx="${cx.toFixed(1)}" cy="${cyMain.toFixed(1)}" r="22" fill="none" stroke="${sig.color}" stroke-width="1.3" stroke-opacity="0.55" class="skl-pulse"/>`;
      }

      // Smart non-overlapping pill tag above/below main circle
      let ty = Math.max(mainTop + 14, yP(b.h) - 18);
      for (const prev of placedMainTags) {
        if (Math.abs(prev.x - cx) < 95 && Math.abs(prev.y - ty) < 18) ty = Math.min(mainTop + mainH - 12, prev.y + 18);
      }
      placedMainTags.push({ x: cx, y: ty });
      const alignEnd = cx > W - 130;
      const alignStart = cx < pl + 80;
      const tx = alignEnd ? cx - 10 : (alignStart ? cx + 10 : cx);
      const anchor = alignEnd ? 'end' : (alignStart ? 'start' : 'middle');
      g += `<text x="${tx.toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="${anchor}" font-size="10.5" font-weight="800" fill="${sig.color}">⭕ ${esc(sig.label)}</text>`;

      // 2. Matching circle on the exact indicator sub-pane (Volume / MACD / KDJ)!
      if (sig.pane === 'vol') {
        const cyV = yV(b.vol);
        g += `<circle cx="${cx.toFixed(1)}" cy="${cyV.toFixed(1)}" r="12" fill="${sig.color}" fill-opacity="0.16" stroke="${sig.color}" stroke-width="2.2"/>`;
      } else if (sig.pane === 'macd') {
        const cyM = yM(dif[li]);
        g += `<circle cx="${cx.toFixed(1)}" cy="${cyM.toFixed(1)}" r="12" fill="${sig.color}" fill-opacity="0.18" stroke="${sig.color}" stroke-width="2.3"/>`;
        g += `<text x="${(alignEnd ? cx - 15 : cx + 14).toFixed(1)}" y="${(cyM + 3.5).toFixed(1)}" text-anchor="${alignEnd ? 'end' : 'start'}" font-size="10" font-weight="800" fill="${sig.color}">${esc(sig.label)}</text>`;
      } else if (sig.pane === 'kdj') {
        const cyK = yK(K[li]);
        g += `<circle cx="${cx.toFixed(1)}" cy="${cyK.toFixed(1)}" r="12" fill="${sig.color}" fill-opacity="0.18" stroke="${sig.color}" stroke-width="2.3"/>`;
        g += `<text x="${(alignEnd ? cx - 15 : cx + 14).toFixed(1)}" y="${(cyK + 3.5).toFixed(1)}" text-anchor="${alignEnd ? 'end' : 'start'}" font-size="10" font-weight="800" fill="${sig.color}">${esc(sig.label)}</text>`;
      }
    });

    // Crosshair group + invisible hit overlay
    g += `<line id="sklCrossX" x1="0" y1="${mainTop}" x2="0" y2="${kdjTop + kdjH}" stroke="#64748b" stroke-dasharray="3 3" stroke-width="1" style="display:none"/>`;
    g += `<rect id="sklHit" x="${pl}" y="${mainTop}" width="${pw}" height="${kdjTop + kdjH - mainTop}" fill="transparent" style="cursor:crosshair"/>`;

    const stage = document.getElementById('sklStage');
    stage.innerHTML = `<div class="skl-hover" id="sklHoverTip"></div><svg id="sklSvg" viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">${g}</svg>`;

    // Interactive hover tooltip
    const hit = document.getElementById('sklHit');
    const crossX = document.getElementById('sklCrossX');
    const tip = document.getElementById('sklHoverTip');
    if (hit && crossX && tip) {
      hit.addEventListener('mousemove', (ev) => {
        const rect = document.getElementById('sklSvg').getBoundingClientRect();
        const mx = ((ev.clientX - rect.left) / rect.width) * W;
        const idx = Math.max(0, Math.min(SHOW - 1, Math.floor((mx - pl) / step)));
        const b = vb[idx];
        const cx = xOf(idx);
        crossX.setAttribute('x1', cx.toFixed(1));
        crossX.setAttribute('x2', cx.toFixed(1));
        crossX.style.display = 'block';
        tip.style.display = 'block';
        const turnStr = b.turn !== null ? ` · 换手 ${b.turn.toFixed(2)}%` : '';
        tip.innerHTML = `<strong>${esc(b.date)}</strong> · 开 ${b.o.toFixed(2)} 高 ${b.h.toFixed(2)} 低 ${b.l.toFixed(2)} 收 <strong style="color:${b.c >= b.o ? '#dc2626' : '#16a34a'}">${b.c.toFixed(2)} (${b.chgPct >= 0 ? '+' : ''}${b.chgPct.toFixed(2)}%)</strong>${turnStr} · DIF ${dif[idx].toFixed(2)} / K ${K[idx].toFixed(1)} D ${D[idx].toFixed(1)}`;
      });
      hit.addEventListener('mouseleave', () => {
        crossX.style.display = 'none';
        tip.style.display = 'none';
      });
    }

    // Signal explanation cards right above chart
    const rBox = document.getElementById('sklReasons');
    if (rBox) {
      const cards = ind.signals.map(sig => {
        const dt = bars[sig.idx] ? bars[sig.idx].date : '';
        return `<div class="skl-rcard" style="border-left:3.5px solid ${sig.color}">
          <div style="font-weight:800;color:${sig.color}"><span class="skl-dot" style="color:${sig.color}"></span>${esc(sig.label)} <span style="font-weight:500;color:#64748b;font-size:10.5px">@ ${esc(dt)}</span></div>
          <div style="margin-top:2px">${esc(sig.detail)}</div>
        </div>`;
      });
      if (meta && meta.extraSummary) {
        cards.unshift(`<div class="skl-rcard" style="border-left:3.5px solid #2563eb">
          <div style="font-weight:800;color:#2563eb">🎯 筛选器原始入选依据</div>
          <div style="margin-top:2px">${esc(meta.extraSummary)}</div>
        </div>`);
      }
      rBox.innerHTML = cards.join('');
    }
  }

  function ensureModal() {
    let ov = document.getElementById('sklModalOverlay');
    if (ov) return ov;
    ov = document.createElement('div');
    ov.id = 'sklModalOverlay';
    ov.className = 'skl-ov';
    ov.innerHTML = `<div class="skl-box">
      <div class="skl-top">
        <div>
          <h3 class="skl-title" id="sklTitle">—</h3>
          <div class="skl-sub" id="sklSub">—</div>
        </div>
        <div class="skl-ctrl">
          <button type="button" class="skl-btn" data-klt="101">日线 1D</button>
          <button type="button" class="skl-btn" data-klt="15">15分钟</button>
          <button type="button" class="skl-btn" data-klt="60">60分钟 1H</button>
          <button type="button" class="skl-btn" data-klt="102">周线 1W</button>
          <a class="skl-btn" id="sklDiagLink" href="diagnose.html" target="_blank" rel="noopener" style="text-decoration:none;background:#eff6ff;color:#1d4ed8;border-color:#93c5fd">🔬 深度诊股&amp;概率</a>
          <button type="button" class="skl-btn" id="sklCloseBtn">✕ 关闭</button>
        </div>
      </div>
      <div class="skl-reasons" id="sklReasons"></div>
      <div class="skl-stage" id="sklStage"><div style="padding:40px;text-align:center;color:#64748b">正在加载实时前复权 K 线并定位指标触发圈…</div></div>
      <div class="skl-legend">
        <span>均线：<b style="color:#f59e0b">MA5</b> · <b style="color:#3b82f6">MA10</b> · <b style="color:#a855f7">MA20</b> · <b style="color:#10b981">MA60</b></span>
        <span>图中圆圈：<b style="color:#ef4444">⭕ 推荐触发位</b> · <b style="color:#dc2626">⭕ 放量起爆</b> · <b style="color:#f59e0b">⭕ MACD金叉</b> · <b style="color:#8b5cf6">⭕ KDJ金叉</b> · <b style="color:#06b6d4">⭕ 底背离</b></span>
      </div>
    </div>`;
    ov.addEventListener('click', e => { if (e.target === ov) ov.classList.remove('open'); });
    document.body.appendChild(ov);
    document.getElementById('sklCloseBtn').addEventListener('click', () => ov.classList.remove('open'));
    ov.querySelectorAll('[data-klt]').forEach(btn => btn.addEventListener('click', () => {
      CUR_KLT = Number(btn.dataset.klt || 101);
      if (CUR_META) loadAndDraw(CUR_META, CUR_KLT);
    }));
    document.addEventListener('keydown', e => { if (e.key === 'Escape') ov.classList.remove('open'); });
    return ov;
  }

  async function loadAndDraw(meta, klt) {
    const ov = ensureModal();
    ov.querySelectorAll('[data-klt]').forEach(b => b.classList.toggle('on', Number(b.dataset.klt) === klt));
    document.getElementById('sklTitle').innerHTML = `📈 ${esc(meta.code)} ${esc(meta.name)} <span class="pill policy-s">${esc(meta.boardLabel || '技术选股')}</span>`
      + (meta.score ? ` <span class="pill bull">评分 ${esc(meta.score)}</span>` : '')
      + (meta.signal ? ` <span class="pill policy-b">${esc(meta.signal)}</span>` : '');
    document.getElementById('sklSub').textContent = `行业：${meta.industry || '—'} · 现价：¥${meta.price || '—'} · 涨幅：${meta.chg || '—'} · 换手率：${meta.turn || '—'} · 量比：${meta.volRatio || '—'} · 移动鼠标至 K 线查看逐根明细`;
    const diagLnk = document.getElementById('sklDiagLink');
    if (diagLnk && meta && meta.code) diagLnk.href = 'diagnose.html?code=' + encodeURIComponent(meta.code);
    document.getElementById('sklStage').innerHTML = '<div style="padding:46px;text-align:center;color:#64748b">⏳ 正在直连东财实时前复权 K 线并计算 MACD / KDJ / 放量触发圈…</div>';
    document.getElementById('sklReasons').innerHTML = '';

    try {
      let bars;
      try {
        bars = await fetchEmKlineJsonp(meta.code, klt, 95);
      } catch (_) {
        if (klt === 101) {
          bars = await fetchTxDailyFallback(meta.code, 95);
        } else {
          throw _;
        }
      }
      const ind = computeIndicators(bars);
      renderChart(bars, ind, meta);
    } catch (err) {
      document.getElementById('sklStage').innerHTML = `<div style="padding:36px;text-align:center;color:#dc2626">❌ K 线加载失败：${esc(err && err.message || err)}（请检查网络或切换「日线 1D」重试）</div>`;
    }
  }

  window.openScreenerKlineModal = function (meta) {
    CUR_META = meta;
    CUR_KLT = meta && meta.defaultKlt ? Number(meta.defaultKlt) : 101;
    const ov = ensureModal();
    ov.classList.add('open');
    loadAndDraw(CUR_META, CUR_KLT);
  };

  // Delegate clicks on Tab 5 日线榜 & 盘中榜 rows
  document.addEventListener('click', (e) => {
    const tr = e.target && e.target.closest ? e.target.closest('#scrRankingWrap tbody tr, #scrIntradayWrap tbody tr') : null;
    if (!tr) return;
    const wrap = tr.closest('#scrRankingWrap, #scrIntradayWrap');
    const isIntra = wrap && wrap.id === 'scrIntradayWrap';
    const tbl = tr.closest('table');
    if (!tbl) return;
    const headers = [...tbl.querySelectorAll('thead th')].map(th => th.textContent.trim());
    const cells = [...tr.querySelectorAll('td')].map(td => td.textContent.trim());
    const get = (name) => {
      const i = headers.indexOf(name);
      return i >= 0 ? cells[i] : '';
    };
    const code = get('代码');
    if (!code || !/\d{6}\.(SH|SZ|BJ)/i.test(code)) return;

    const parts = [];
    if (get('MACD')) parts.push('MACD:' + get('MACD'));
    if (get('KDJ')) parts.push('KDJ:' + get('KDJ'));
    if (get('背离') && get('背离') !== '—') parts.push('背离:' + get('背离'));
    if (get('金叉') && get('金叉') !== '—') parts.push('金叉:' + get('金叉'));
    if (get('日线')) parts.push(`日/周/月:${get('日线')}/${get('周线')}/${get('月线')}`);
    else if (get('周线')) parts.push(`1H/周/月:${get('1H方向')}/${get('周线')}/${get('月线')}`);

    window.openScreenerKlineModal({
      code: code.toUpperCase(),
      name: get('名称').replace(/\s*📈\s*$/u, '').trim(),
      boardLabel: isIntra ? '⚡ 15m 盘中强势榜' : '📋 日线多周期共振榜',
      score: isIntra ? get('盘中分') : get('评分'),
      signal: get('信号') || get('来源') || get('档位'),
      industry: get('行业'),
      price: get('现价'),
      chg: get('涨幅'),
      turn: get('换手率'),
      volRatio: get('量比'),
      extraSummary: parts.join(' · '),
      defaultKlt: isIntra ? 15 : 101,
    });
  });
})();
