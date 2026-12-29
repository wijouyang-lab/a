/* Independent Tab 5: Live Integration of wijouyang-lab/stock (A股技术选股筛选器)
 *
 * Fetches live `/stock/api/all.json` directly from the same GitHub Pages origin
 * (`https://wijouyang-lab.github.io/stock/api/all.json`) with automatic 60-second refresh
 * and graceful fallback to local cached snapshot `./dashboard/data/stock_screener_snapshot.json`.
 * Completely read-only & isolated from CN-500000-001 paper ledger.
 */
(function () {
  'use strict';

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = v => { const n = Number(v); return isFinite(n) ? n : null; };

  let DATA = null;
  let DATA_SOURCE_LABEL = '';
  let LIVE_TURNOVER = {};
  let rankFilter = 'all';
  let rankSearch = '';
  let intraFilter = 'no_st';

  function toTxSym(code) {
    const s = String(code || '').trim().toUpperCase();
    const parts = s.split('.');
    if (parts.length !== 2) return null;
    const pfx = parts[1] === 'SH' ? 'sh' : (parts[1] === 'SZ' ? 'sz' : (parts[1] === 'BJ' ? 'bj' : ''));
    return pfx ? (pfx + parts[0]) : null;
  }

  function loadTxChunk(syms) {
    return new Promise(resolve => {
      if (!syms.length) { resolve(); return; }
      const sc = document.createElement('script');
      sc.charset = 'gbk';
      sc.async = true;
      sc.src = 'https://qt.gtimg.cn/q=' + syms.join(',') + '&_=' + Date.now();
      const done = () => {
        if (sc.parentNode) sc.parentNode.removeChild(sc);
        resolve();
      };
      const timer = setTimeout(done, 4500);
      sc.onload = () => { clearTimeout(timer); done(); };
      sc.onerror = () => { clearTimeout(timer); done(); };
      document.head.appendChild(sc);
    });
  }

  async function enrichLiveTurnovers(data) {
    const nextMap = Object.assign({}, LIVE_TURNOVER);
    const codeSet = new Set();
    if (data && data.ranking && data.ranking.columns && data.ranking.rows) {
      const iCode = data.ranking.columns.indexOf('代码');
      const iTurn = data.ranking.columns.indexOf('换手率');
      for (const r of data.ranking.rows) {
        const c = String(r[iCode] || '').trim().toUpperCase();
        if (!c) continue;
        codeSet.add(c);
        if (iTurn >= 0) {
          const tv = num(r[iTurn]);
          if (tv !== null && nextMap[c] === undefined) nextMap[c] = tv;
        }
      }
    }
    if (data && data.intraday && data.intraday.columns && data.intraday.rows) {
      const iCode = data.intraday.columns.indexOf('代码');
      const iTurn = data.intraday.columns.indexOf('换手率');
      for (const r of data.intraday.rows) {
        const c = String(r[iCode] || '').trim().toUpperCase();
        if (!c) continue;
        codeSet.add(c);
        if (iTurn >= 0) {
          const tv = num(r[iTurn]);
          if (tv !== null) nextMap[c] = tv;
        }
      }
    }
    LIVE_TURNOVER = nextMap;

    const pairs = [];
    for (const c of codeSet) {
      const sym = toTxSym(c);
      if (sym) pairs.push([c, sym]);
    }
    for (let i = 0; i < pairs.length; i += 45) {
      const slice = pairs.slice(i, i + 45);
      await loadTxChunk(slice.map(p => p[1]));
      for (const [c, sym] of slice) {
        const raw = window['v_' + sym];
        if (typeof raw === 'string' && raw.includes('~')) {
          const parts = raw.split('~');
          const tv = num(parts[38]);
          if (tv !== null && tv >= 0) LIVE_TURNOVER[c] = tv;
        }
      }
    }
  }

  const SOURCES = [
    { url: '/stock/api/all.json', label: '线上实时联动 (/stock/api/all.json)' },
    { url: 'https://wijouyang-lab.github.io/stock/api/all.json', label: 'GitHub Pages 实时源' },
    { url: './dashboard/data/stock_screener_snapshot.json', label: '本地兜底快照' },
  ];

  async function fetchLiveScreener() {
    const bust = '?t=' + Date.now();
    for (const src of SOURCES) {
      try {
        const res = await fetch(src.url + bust, { cache: 'no-store' });
        if (!res.ok) continue;
        const j = await res.json();
        if (j && (j.ranking || j.intraday)) {
          DATA = j;
          DATA_SOURCE_LABEL = src.label;
          return j;
        }
      } catch (_) {}
    }
    return null;
  }

  function bjNow() {
    const d = new Date();
    return new Date(d.getTime() + (d.getTimezoneOffset() + 480) * 60000);
  }
  function hm(mm) {
    const h = Math.floor(mm / 60), m = mm % 60;
    return (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m;
  }
  function dur(ms) {
    const s = Math.max(0, Math.floor(ms / 1000));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    if (h > 0) return h + ' 小时 ' + m + ' 分';
    if (m > 0) return m + ' 分 ' + sec + ' 秒';
    return sec + ' 秒';
  }
  function nextCandidates(bj) {
    const out = [];
    for (let off = 0; off <= 3; off++) {
      const d = new Date(bj.getTime() + off * 86400000);
      const wd = d.getDay();
      if (wd === 0 || wd === 6) continue;
      const y = d.getFullYear(), mo = d.getMonth(), da = d.getDate();
      const marks = [];
      for (let t = 9 * 60 + 45; t <= 11 * 60 + 30; t += 15) marks.push(t);
      for (let u = 13 * 60 + 15; u <= 15 * 60; u += 15) marks.push(u);
      for (const mk of marks) {
        const ts = new Date(y, mo, da, Math.floor(mk / 60), mk % 60).getTime();
        if (ts > bj.getTime() + 20000) {
          out.push({ ts, label: (off === 0 ? '盘中榜 ' : '明日盘中 ') + hm(mk), kind: 'intra' });
        }
      }
      const tsd = new Date(y, mo, da, 22, 30).getTime();
      if (tsd > bj.getTime() + 20000) {
        out.push({ ts: tsd, label: '日线榜 ' + (off === 0 ? '今晚' : '明晚') + ' 22:30', kind: 'daily' });
      }
    }
    out.sort((a, b) => a.ts - b.ts);
    return out;
  }
  function inSession(bj) {
    const wd = bj.getDay();
    if (wd === 0 || wd === 6) return false;
    const mins = bj.getHours() * 60 + bj.getMinutes();
    return (mins >= 570 && mins <= 690) || (mins >= 780 && mins <= 900);
  }

  function renderHealthAndCountdown() {
    const hEl = document.getElementById('scrHealthBar');
    const cEl = document.getElementById('scrCountdownBar');
    const tsStr = (DATA && (DATA.data_ts || DATA.intraday_ts)) || '';
    if (hEl) {
      if (!tsStr) {
        hEl.innerHTML = `<span class="pill bear">⚠️ 暂未获取到筛选器数据</span>`;
      } else {
        const t = new Date(tsStr);
        const h = (Date.now() - t.getTime()) / 3600000;
        const human = h < 1 ? '不到 1 小时' : (h < 48 ? Math.round(h) + ' 小时' : Math.round(h / 24) + ' 天');
        const when = DATA.generated_at || tsStr.replace('T', ' ').slice(0, 19);
        const cls = h <= 30 ? 'ok' : (h <= 80 ? 'warn' : 'bad');
        const bg = cls === 'ok' ? '#ecfdf5;color:#065f46;border-color:#a7f3d0' : (cls === 'warn' ? '#fffbeb;color:#92400e;border-color:#fde68a' : '#fef2f2;color:#991b1b;border-color:#fca5a5');
        const icon = cls === 'ok' ? '✅ 数据正常' : (cls === 'warn' ? '⚠️ 数据可能待更新' : '❌ 数据已过期');
        hEl.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 12px;border-radius:10px;border:1px solid;background:${bg};font-size:12.5px;font-weight:650">
          <span>${icon} · 榜单生成于 <strong>${esc(when)}</strong>（${esc(human)}前）· 来源：${esc(DATA_SOURCE_LABEL)}</span>
          <span style="font-size:11.5px;opacity:.85">盘中快照：${esc((DATA.intraday_ts || '—').replace('T', ' ').slice(0, 19))}</span>
        </div>`;
      }
    }
    if (cEl) {
      const bj = bjNow();
      const cand = nextCandidates(bj);
      const intra = cand.find(x => x.kind === 'intra');
      const daily = cand.find(x => x.kind === 'daily');
      const parts = [];
      if (intra) {
        const open = inSession(bj);
        parts.push(`⏱️ 盘中榜(15m)：${open ? '下次' : '休市中，下次'} <strong>${esc(intra.label.replace('盘中榜 ', ''))}</strong>（还有 ${esc(dur(intra.ts - bj.getTime()))}）`);
      }
      if (daily) {
        parts.push(`📅 日线榜(22:30)：下次 <strong>${esc(daily.label.replace('日线榜 ', ''))}</strong>（还有 ${esc(dur(daily.ts - bj.getTime()))}）`);
      }
      cEl.innerHTML = parts.length ? parts.join(' &nbsp;|&nbsp; ') : '下个交易日开盘前无更新';
    }
  }

  function badgeCell(colName, val) {
    const v = String(val ?? '—');
    if (colName === '档位') {
      const cls = v === '核心' ? 'policy-s' : (v === '观察' ? 'bull' : 'neutral');
      return `<span class="pill ${cls}">${esc(v)}</span>`;
    }
    if (colName === '信号') {
      return v === '买入' ? `<span class="pill policy-s">🔥 买入</span>` : `<span class="pill neutral">${esc(v)}</span>`;
    }
    if (['MACD', 'KDJ', '日线', '周线', '月线', '1H方向', '金叉', '背离', '1H背离'].includes(colName)) {
      if (v === '多头' || v === '金叉' || v === '底背离' || /金叉/.test(v)) return `<span class="up" style="font-weight:700">${esc(v)}</span>`;
      if (v === '空头' || v === '死叉' || v === '顶背离') return `<span class="down">${esc(v)}</span>`;
      return `<span style="color:#94a3b8">${esc(v)}</span>`;
    }
    if (['涨幅', '涨跌', '15分%', '距MA20', '平均涨幅'].includes(colName)) {
      const nv = num(v);
      if (nv === null) return esc(v);
      const suffix = (colName === '涨幅' || colName === '15分%' || colName === '距MA20' || colName === '平均涨幅') ? '%' : '';
      const cls = nv > 0 ? 'up' : (nv < 0 ? 'down' : '');
      return `<span class="num ${cls}" style="font-weight:700">${nv > 0 ? '+' : ''}${v}${suffix}</span>`;
    }
    if (colName === '换手率') {
      const nv = num(v);
      if (nv === null) return '<span style="color:#94a3b8">—</span>';
      const col = nv >= 15 ? '#dc2626' : (nv >= 5 ? '#d97706' : '#475569');
      const fw = nv >= 5 ? '700' : '500';
      return `<span class="num" style="color:${col};font-weight:${fw}">${nv.toFixed(2)}%</span>`;
    }
    if (colName === '上涨占比') {
      const nv = num(v);
      return nv !== null ? `<span class="num up" style="font-weight:700">${(nv * 100).toFixed(0)}%</span>` : esc(v);
    }
    if (colName === '评分' || colName === '盘中分') {
      const nv = num(v);
      const col = nv !== null && nv >= 80 ? '#dc2626' : (nv !== null && nv >= 70 ? '#ea580c' : '#334155');
      return `<strong class="num" style="color:${col}">${esc(v)}</strong>`;
    }
    if (colName === '名称') {
      return `<strong>${esc(v)}</strong> <span style="opacity:.62;font-size:11px" title="点击查看实时K线图与指标推荐圈注">📈</span>`;
    }
    if (colName === '代码') {
      return `<strong>${esc(v)}</strong>`;
    }
    return esc(v);
  }

  function renderRanking() {
    const wrap = document.getElementById('scrRankingWrap');
    if (!wrap || !DATA || !DATA.ranking) return;
    const cols = DATA.ranking.columns || [];
    const idxSig = cols.indexOf('信号'), idxTier = cols.indexOf('档位'), idxTurn = cols.indexOf('换手率'), idxCode = cols.indexOf('代码');
    const idxD = cols.indexOf('日线'), idxW = cols.indexOf('周线'), idxM = cols.indexOf('月线');
    const rows = (DATA.ranking.rows || []).filter(r => {
      const tv = idxTurn >= 0 ? num(r[idxTurn]) : (idxCode >= 0 ? LIVE_TURNOVER[String(r[idxCode] || '').toUpperCase()] ?? null : null);
      if (rankFilter === 'buy' && r[idxSig] !== '买入') return false;
      if (rankFilter === 'core' && r[idxTier] !== '核心') return false;
      if (rankFilter === 'dwm' && !(r[idxD] === '多头' && r[idxW] === '多头' && r[idxM] === '多头')) return false;
      if (rankFilter === 'turn_sweet' && !(tv !== null && tv >= 5 && tv <= 15)) return false;
      if (rankFilter === 'turn_hot' && !(tv !== null && tv >= 15)) return false;
      if (rankSearch) {
        const hay = r.join(' ').toLowerCase();
        if (!hay.includes(rankSearch.toLowerCase())) return false;
      }
      return true;
    });
    if (!rows.length) {
      wrap.innerHTML = '<div style="padding:14px;color:#64748b;font-size:12.5px">当前筛选条件下暂无日线榜标的。</div>';
      return;
    }
    const rightCols = new Set(['评分', '涨幅', '现价', '涨跌', '换手率', '量比', '行业排名']);
    const thead = '<tr>' + cols.map(c => `<th style="${rightCols.has(c) ? 'text-align:right' : ''}">${esc(c)}</th>`).join('') + '</tr>';
    const tbody = rows.map(r => '<tr>' + r.map((v, i) => `<td style="${rightCols.has(cols[i]) ? 'text-align:right' : ''}">${badgeCell(cols[i], v)}</td>`).join('') + '</tr>').join('');
    wrap.innerHTML = `<div class="table-wrap"><table><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
  }

  function renderIntraday() {
    const wrap = document.getElementById('scrIntradayWrap');
    if (!wrap || !DATA || !DATA.intraday) return;
    const rawCols = DATA.intraday.columns || [];
    const hasTurn = rawCols.includes('换手率');
    const volIdx = rawCols.indexOf('量比');
    const insertAt = volIdx >= 0 ? volIdx : Math.min(rawCols.length, 10);
    const cols = hasTurn ? rawCols.slice() : [...rawCols.slice(0, insertAt), '换手率', ...rawCols.slice(insertAt)];

    const idxCodeRaw = rawCols.indexOf('代码');
    const idxTurnRaw = rawCols.indexOf('换手率');
    const idxNmRaw = rawCols.indexOf('名称'), idxSrcRaw = rawCols.indexOf('来源'), idxGcRaw = rawCols.indexOf('金叉'), idxDivRaw = rawCols.indexOf('1H背离');

    const enrichedRows = (DATA.intraday.rows || []).map(r => {
      const code = idxCodeRaw >= 0 ? String(r[idxCodeRaw] || '').trim().toUpperCase() : '';
      const rawTv = idxTurnRaw >= 0 ? num(r[idxTurnRaw]) : null;
      const tv = rawTv !== null ? rawTv : (LIVE_TURNOVER[code] !== undefined ? LIVE_TURNOVER[code] : null);
      const rowOut = hasTurn
        ? r.map((v, i) => (i === idxTurnRaw && rawTv === null && tv !== null) ? tv.toFixed(2) : v)
        : [...r.slice(0, insertAt), tv !== null ? tv.toFixed(2) : '—', ...r.slice(insertAt)];
      return { raw: r, row: rowOut, tv };
    }).filter(({ raw, tv }) => {
      const nm = String(raw[idxNmRaw] || '').toUpperCase();
      if (intraFilter === 'no_st' && nm.includes('ST')) return false;
      if (intraFilter === 'ind_first' && raw[idxSrcRaw] !== '行业优先') return false;
      if (intraFilter === 'signal' && !((raw[idxGcRaw] && raw[idxGcRaw] !== '—') || raw[idxDivRaw] === '底背离')) return false;
      if (intraFilter === 'turn_active' && (nm.includes('ST') || !(tv !== null && tv >= 5))) return false;
      if (intraFilter === 'turn_hot' && (nm.includes('ST') || !(tv !== null && tv >= 15))) return false;
      return true;
    });

    if (!enrichedRows.length) {
      wrap.innerHTML = '<div style="padding:14px;color:#64748b;font-size:12.5px">当前筛选条件下暂无盘中榜标的。</div>';
      return;
    }
    const rightCols = new Set(['#', '盘中分', '涨幅', '现价', '涨跌', '15分%', 'K线收', '距MA20', '换手率', '量比']);
    const thead = '<tr>' + cols.map(c => `<th style="${rightCols.has(c) ? 'text-align:right' : ''}">${esc(c)}</th>`).join('') + '</tr>';
    const tbody = enrichedRows.map(({ row }) => '<tr>' + row.map((v, i) => `<td style="${rightCols.has(cols[i]) ? 'text-align:right' : ''}">${badgeCell(cols[i], v)}</td>`).join('') + '</tr>').join('');
    wrap.innerHTML = `<div class="table-wrap"><table><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
  }

  function renderIndustryAndAlerts() {
    const indWrap = document.getElementById('scrIndustryWrap');
    if (indWrap && DATA && DATA.industry) {
      const cols = DATA.industry.columns || [];
      const rows = DATA.industry.rows || [];
      if (rows.length) {
        const rightCols = new Set(['#', '家数', '平均涨幅', '上涨占比', '成交额(万)']);
        const thead = '<tr>' + cols.map(c => `<th style="${rightCols.has(c) ? 'text-align:right' : ''}">${esc(c === '成交额(万)' ? '成交额(亿)' : c)}</th>`).join('') + '</tr>';
        const tbody = rows.map(r => '<tr>' + r.map((v, i) => {
          let cell = badgeCell(cols[i], v);
          if (cols[i] === '成交额(万)') {
            const nv = num(v);
            cell = nv !== null ? `<span class="num">${(nv / 10000).toFixed(2)} 亿</span>` : esc(v);
          }
          return `<td style="${rightCols.has(cols[i]) ? 'text-align:right' : ''}">${cell}</td>`;
        }).join('') + '</tr>').join('');
        indWrap.innerHTML = `<div class="table-wrap"><table><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
      } else {
        indWrap.innerHTML = '<div style="padding:12px;color:#64748b;font-size:12.5px">暂无细分行业强度数据。</div>';
      }
    }

    const alWrap = document.getElementById('scrAlertsWrap');
    if (alWrap && DATA && DATA.alerts) {
      const cols = DATA.alerts.columns || [];
      const rows = DATA.alerts.rows || [];
      if (rows.length && cols.length) {
        const thead = '<tr>' + cols.map(c => `<th>${esc(c)}</th>`).join('') + '</tr>';
        const tbody = rows.map(r => '<tr>' + r.map(v => `<td>${esc(v)}</td>`).join('') + '</tr>').join('');
        alWrap.innerHTML = `<div class="table-wrap"><table><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
      } else {
        alWrap.innerHTML = '<div style="padding:12px;color:#64748b;font-size:12.5px">✅ 今日暂无触发的盘中异动告警。</div>';
      }
    }
  }

  function renderKpis() {
    const el = document.getElementById('scrKpis');
    if (!el || !DATA) return;
    const rCols = (DATA.ranking && DATA.ranking.columns) || [];
    const rRows = (DATA.ranking && DATA.ranking.rows) || [];
    const iCols = (DATA.intraday && DATA.intraday.columns) || [];
    const iRows = (DATA.intraday && DATA.intraday.rows) || [];
    const indRows = (DATA.industry && DATA.industry.rows) || [];
    const alRows = (DATA.alerts && DATA.alerts.rows) || [];

    const buyCnt = rRows.filter(r => r[rCols.indexOf('信号')] === '买入').length;
    const coreCnt = rRows.filter(r => r[rCols.indexOf('档位')] === '核心').length;
    const rTurns = rRows.map(r => num(r[rCols.indexOf('换手率')])).filter(v => v !== null);
    const avgRTurn = rTurns.length ? (rTurns.reduce((a, b) => a + b, 0) / rTurns.length).toFixed(1) + '%' : '—';
    const iCodeIdx = iCols.indexOf('代码');
    const iTurns = iRows.map(r => {
      const c = iCodeIdx >= 0 ? String(r[iCodeIdx] || '').trim().toUpperCase() : '';
      return LIVE_TURNOVER[c] !== undefined ? LIVE_TURNOVER[c] : null;
    }).filter(v => v !== null);
    const avgITurn = iTurns.length ? (iTurns.reduce((a, b) => a + b, 0) / iTurns.length).toFixed(1) + '%' : '加载中';
    const topIntra = iRows[0] ? `${iRows[0][iCols.indexOf('名称')]} (${iRows[0][iCols.indexOf('盘中分')]}分)` : '—';
    const topInd = indRows.slice(0, 3).map(r => `${r[1]}(+${r[3]}%)`).join(' · ') || '—';

    el.innerHTML = [
      `<div class="sw-kpi"><div class="sk-lbl">📋 日线共振榜 (ranking.csv)</div><div class="sk-val"><strong>${rRows.length}</strong> 只 · <span class="up">核心 ${coreCnt} / 买入 ${buyCnt}</span> · 均换手 <strong>${avgRTurn}</strong></div></div>`,
      `<div class="sw-kpi"><div class="sk-lbl">⚡ 15m 盘中强势榜</div><div class="sk-val"><strong>${iRows.length}</strong> 只 · 榜首 <span class="up">${esc(topIntra)}</span> · 均换手 <strong>${avgITurn}</strong></div></div>`,
      `<div class="sw-kpi"><div class="sk-lbl">🔥 细分行业强度 Top 3</div><div class="sk-val"><span class="up">${esc(topInd)}</span></div></div>`,
      `<div class="sw-kpi"><div class="sk-lbl">🔔 今日盘中告警</div><div class="sk-val">${alRows.length ? `<span class="up">${alRows.length} 条触发</span>` : '0 条（平稳运行）'}</div></div>`,
    ].join('');
  }

  function renderAll() {
    renderHealthAndCountdown();
    if (!DATA) return;
    renderKpis();
    renderRanking();
    renderIntraday();
    renderIndustryAndAlerts();
  }

  async function init() {
    if (!document.getElementById('tab-screener')) return;

    document.querySelectorAll('#scrRankFilterBar .flt-btn').forEach(b => b.addEventListener('click', () => {
      document.querySelectorAll('#scrRankFilterBar .flt-btn').forEach(x => x.classList.remove('on'));
      b.classList.add('on');
      rankFilter = b.dataset.f || 'all';
      renderRanking();
    }));
    const sInp = document.getElementById('scrRankSearch');
    if (sInp) sInp.addEventListener('input', () => { rankSearch = sInp.value.trim(); renderRanking(); });

    document.querySelectorAll('#scrIntraFilterBar .flt-btn').forEach(b => b.addEventListener('click', () => {
      document.querySelectorAll('#scrIntraFilterBar .flt-btn').forEach(x => x.classList.remove('on'));
      b.classList.add('on');
      intraFilter = b.dataset.f || 'no_st';
      renderIntraday();
    }));

    const refBtn = document.getElementById('scrManualRefreshBtn');
    if (refBtn) refBtn.addEventListener('click', async () => {
      refBtn.textContent = '⏳ 刷新中…';
      await fetchLiveScreener();
      renderAll();
      await enrichLiveTurnovers(DATA);
      renderAll();
      refBtn.textContent = '🔄 立即刷新';
    });

    await fetchLiveScreener();
    renderAll();
    enrichLiveTurnovers(DATA).then(() => renderAll());

    // Live countdown every 1s & live data re-fetch every 60s
    setInterval(renderHealthAndCountdown, 1000);
    setInterval(async () => {
      await fetchLiveScreener();
      renderAll();
      await enrichLiveTurnovers(DATA);
      renderAll();
    }, 60000);
  }

  if (document.readyState === 'loading') {
    window.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
