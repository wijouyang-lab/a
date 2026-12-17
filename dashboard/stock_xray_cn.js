/* Click-to-Inspect A-Share Holding X-Ray Modal (30D Price SVG + Entry/Stop Line + Euler Risk + ADV20 Impact) */
(function () {
  'use strict';
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const cny = v => (v === null || v === undefined || !isFinite(Number(v))) ? '—' : ('¥' + Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));

  let POS_MAP = {};
  let XRAY_MAP = {};

  const MODAL_CSS = `
    .xray-ov{position:fixed;inset:0;background:rgba(15,23,42,.56);z-index:9995;display:none;align-items:center;justify-content:center;padding:16px;backdrop-filter:blur(3px)}
    .xray-ov.open{display:flex}
    .xray-box{width:min(680px,96vw);max-height:90vh;overflow:auto;background:#fff;color:#0f172a;border-radius:16px;padding:18px 20px;box-shadow:0 20px 50px rgba(15,23,42,.3);border:1px solid #e2e8f0}
    html.cn-dark .xray-box{background:#111827;color:#e2e8f0;border-color:#334155}
    .xray-h{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;margin-bottom:12px}
    .xray-close{border:1px solid #cbd5e1;background:transparent;color:inherit;border-radius:8px;padding:4px 10px;cursor:pointer;font-weight:700}
    .xray-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:8px;margin-bottom:12px}
    .xray-kpi{padding:8px 10px;border-radius:10px;border:1px solid #e2e8f0;background:#f8fafc}
    html.cn-dark .xray-kpi{background:#0f172a;border-color:#1f2937}
    .xray-kpi .xl{font-size:11px;color:#64748b}.xray-kpi .xv{font-size:14.5px;font-weight:800;margin-top:2px;font-variant-numeric:tabular-nums}
    #momPositionsWrap tbody tr{cursor:pointer}
    #momPositionsWrap tbody tr:hover td{background:rgba(37,99,235,.06)!important}
  `;
  const st = document.createElement('style');
  st.textContent = MODAL_CSS;
  document.head.appendChild(st);

  function ensureModal() {
    let ov = document.getElementById('cnXrayOverlay');
    if (ov) return ov;
    ov = document.createElement('div');
    ov.id = 'cnXrayOverlay';
    ov.className = 'xray-ov';
    ov.innerHTML = `<div class="xray-box"><div class="xray-h"><div><h3 id="xrayTitle" style="margin:0;font-size:17px">—</h3><div id="xraySub" style="font-size:12px;color:#64748b;margin-top:2px">—</div></div><button type="button" class="xray-close" id="xrayCloseBtn">✕ 关闭</button></div><div class="xray-kpis" id="xrayKpis"></div><div id="xrayChart"></div><div id="xrayFoot" style="font-size:11.5px;color:#64748b;margin-top:10px"></div></div>`;
    ov.addEventListener('click', e => { if (e.target === ov) ov.classList.remove('open'); });
    document.body.appendChild(ov);
    document.getElementById('xrayCloseBtn').addEventListener('click', () => ov.classList.remove('open'));
    return ov;
  }

  function renderSvg(dates, closes, entryPx, stopPx) {
    if (!closes || closes.length < 2) return '<div style="padding:18px;text-align:center;color:#64748b;font-size:12px">暂无近 30 日历史走势数据。</div>';
    const W = 620, H = 180, pl = 52, pr = 14, pt = 14, pb = 24, pw = W - pl - pr, ph = H - pt - pb;
    const extra = [entryPx, stopPx].filter(v => v && isFinite(v) && v > 0);
    const mn = Math.min(...closes, ...extra) * 0.985;
    const mx = Math.max(...closes, ...extra) * 1.015;
    const xOf = i => pl + (i / (closes.length - 1)) * pw;
    const yOf = v => pt + ph - ((v - mn) / Math.max(mx - mn, 1e-6)) * ph;
    const isUp = closes[closes.length - 1] >= closes[0];
    const strokeCol = isUp ? '#dc2626' : '#16a34a';
    const path = closes.map((v, i) => `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(' ');
    let lines = '';
    if (entryPx > 0) {
      const ye = yOf(entryPx);
      lines += `<line x1="${pl}" y1="${ye.toFixed(1)}" x2="${W - pr}" y2="${ye.toFixed(1)}" stroke="#2563eb" stroke-dasharray="4 3" stroke-width="1.3"/><text x="${W - pr - 2}" y="${(ye - 4).toFixed(1)}" text-anchor="end" font-size="10" fill="#2563eb">成本 ¥${entryPx.toFixed(2)}</text>`;
    }
    if (stopPx > 0) {
      const ys = yOf(stopPx);
      lines += `<line x1="${pl}" y1="${ys.toFixed(1)}" x2="${W - pr}" y2="${ys.toFixed(1)}" stroke="#dc2626" stroke-dasharray="3 3" stroke-width="1.4"/><text x="${W - pr - 2}" y="${(ys - 4).toFixed(1)}" text-anchor="end" font-size="10" fill="#dc2626">移动止损 ¥${stopPx.toFixed(2)}</text>`;
    }
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:185px;display:block;border-radius:10px;background:rgba(148,163,184,.06)">
      <text x="${pl - 6}" y="${pt + 10}" text-anchor="end" font-size="10" fill="#64748b">¥${mx.toFixed(2)}</text>
      <text x="${pl - 6}" y="${H - pb}" text-anchor="end" font-size="10" fill="#64748b">¥${mn.toFixed(2)}</text>
      <text x="${pl}" y="${H - 6}" font-size="10" fill="#64748b">${esc(dates[0] || '')}</text>
      <text x="${W - pr}" y="${H - 6}" text-anchor="end" font-size="10" fill="#64748b">${esc(dates[dates.length - 1] || '')}</text>
      ${lines}
      <path d="${path}" fill="none" stroke="${strokeCol}" stroke-width="2.2"/>
    </svg>`;
  }

  function openXray(ticker) {
    const tk = String(ticker || '').toUpperCase().trim();
    const p = POS_MAP[tk];
    if (!p) return;
    const x = XRAY_MAP[tk] || {};
    const eu = x.euler || {};
    const ov = ensureModal();
    document.getElementById('xrayTitle').textContent = `🔬 ${tk} · ${p.name || tk} 持仓 X-Ray 透视`;
    document.getElementById('xraySub').textContent = `${p.is_etf ? '场内 ETF (免个股止损 / 零卖出印花税)' : 'A股个股 (±10%/20%涨跌停 · 移动止损保护)'} · 主线/行业：${p.industry || '—'} · 建仓日 ${p.entry_date || '—'}`;
    const sp = Number(p.stop_price || 0);
    const lp = Number(p.last_price || 0);
    const cush = (sp > 0 && lp > 0) ? `+${((lp / sp - 1) * 100).toFixed(1)}%` : 'ETF免止损';
    document.getElementById('xrayKpis').innerHTML = [
      { l: '持仓市值 / 权重', v: `${cny(p.market_value)} (${Number(p.weight_pct || 0).toFixed(1)}%)` },
      { l: '最新价 / 成本价', v: `¥${lp.toFixed(3)} / ¥${Number(p.entry_price || 0).toFixed(3)}` },
      { l: '欧拉风险贡献占比', v: eu.risk_contrib_pct !== undefined ? `${Number(eu.risk_contrib_pct).toFixed(2)}%` : '—' },
      { l: '止损安全垫 / ADV20冲击', v: `${cush} · ${eu.impact_bps !== undefined ? eu.impact_bps + 'bps' : '—'}` },
    ].map(k => `<div class="xray-kpi"><div class="xl">${esc(k.l)}</div><div class="xv">${esc(k.v)}</div></div>`).join('');
    document.getElementById('xrayChart').innerHTML = renderSvg(x.dates || [], x.closes || [], Number(p.entry_price || 0), sp);
    document.getElementById('xrayFoot').textContent = `提示：点击任意持仓行即可透视近 35 日走势、成本线、移动止损线与欧拉风险贡献；自身60D年化波动 ${eu.asset_vol_ann_pct !== undefined ? eu.asset_vol_ann_pct + '%' : '—'}，近20日均成交额 ${eu.adv20_yi !== undefined ? eu.adv20_yi + ' 亿元' : '—'}。`;
    ov.classList.add('open');
  }

  Promise.all([
    fetch('./dashboard/data/a_strategy.json?t=' + Date.now(), { cache: 'no-store' }).then(r => r.ok ? r.json() : null).catch(() => null),
    fetch('./dashboard/data/xray_history_cn.json?t=' + Date.now(), { cache: 'no-store' }).then(r => r.ok ? r.json() : null).catch(() => null),
  ]).then(([st, xr]) => {
    if (st && st.portfolio && st.portfolio.positions) {
      st.portfolio.positions.forEach(p => { if (p.ticker) POS_MAP[String(p.ticker).toUpperCase()] = p; });
    }
    if (xr && xr.tickers) XRAY_MAP = xr.tickers;
  });

  document.addEventListener('click', e => {
    const tr = e.target && e.target.closest ? e.target.closest('#momPositionsWrap tbody tr') : null;
    if (!tr) return;
    const codeEl = tr.querySelector('td strong');
    if (codeEl && codeEl.textContent) openXray(codeEl.textContent.trim());
  });
})();
