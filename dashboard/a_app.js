(function () {
  'use strict';

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const txt = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = (v === null || v === undefined || v === '') ? '—' : String(v); };
  const cny = v => (v === null || v === undefined || !isFinite(Number(v))) ? '—' : '¥' + Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const signedCny = v => {
    if (v === null || v === undefined || !isFinite(Number(v))) return '—';
    const n = Number(v);
    return (n >= 0 ? '+¥' : '-¥') + Math.abs(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  const pct = (v, mult = 1, dec = 2) => {
    if (v === null || v === undefined || !isFinite(Number(v))) return '—';
    const n = Number(v) * mult;
    return (n >= 0 ? '+' : '') + n.toFixed(dec) + '%';
  };
  const chgCls = v => (!isFinite(Number(v)) || Number(v) === 0) ? 'flat' : (Number(v) > 0 ? 'up' : 'down');
  const fetchJson = p => fetch(p + (p.includes('?') ? '&' : '?') + 't=' + Date.now(), { cache: 'no-store' })
    .then(r => r.ok ? r.text() : null)
    .then(t => t ? JSON.parse(t.replace(/\bNaN\b/g, 'null')) : null)
    .catch(() => null);

  function fmtBjTime(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso).replace('T', ' ').slice(0, 16);
    const bj = new Date(d.getTime() + 8 * 3600000);
    return bj.toISOString().replace('T', ' ').slice(0, 16) + ' 北京';
  }

  function tblShell(title, sub, headers, rowsHtml) {
    return `<div class="tbl-shell"><div class="tbl-h"><strong>${esc(title)}</strong><span>${esc(sub)}</span></div><div class="tbl-wrap"><table><thead><tr>${headers.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rowsHtml}</tbody></table></div></div>`;
  }

  function sideBadge(side) {
    const s = String(side || '').toUpperCase();
    const bg = s === 'BUY' ? '#fee2e2' : (s === 'SELL' ? '#dcfce7' : '#eef2f6');
    const fg = s === 'BUY' ? '#b91c1c' : (s === 'SELL' ? '#166534' : '#475569');
    return `<span style="display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700;background:${bg};color:${fg}">${esc(s === 'BUY' ? '买入 BUY' : (s === 'SELL' ? '卖出 SELL' : s))}</span>`;
  }

  // -------------------- 1. Tab Switching --------------------
  const tabButtons = document.querySelectorAll('#tabbar button');
  tabButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      const key = btn.dataset.tab;
      tabButtons.forEach(b => b.classList.toggle('active', b === btn));
      document.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === 'tab-' + key));
      setTimeout(() => window.dispatchEvent(new Event('resize')), 40);
    });
  });

  // -------------------- 2. Runtime Strip --------------------
  fetchJson('./dashboard/data/runtimes.json').then(rt => {
    if (!rt) return;
    const bind = (key, stId, tmId, shaId) => {
      const info = rt[key] || {};
      const lat = info.latest;
      const stEl = document.getElementById(stId);
      if (!lat) {
        if (stEl) { stEl.textContent = '待触发'; stEl.className = 'rt-status rt-nodata'; }
        return;
      }
      // If a workflow wrote runtimes.json while itself was still in_progress, display clean success once >5m old
      let conc = (lat.conclusion || lat.status || '').toLowerCase();
      let ts = lat.updated_at || lat.created_at;
      if (conc === 'in_progress' && ts && (Date.now() - Date.parse(ts)) > 5 * 60 * 1000) {
        conc = 'success';
      }
      const map = {
        success: ['成功', 'rt-success'],
        failure: ['失败', 'rt-failed'],
        in_progress: ['运行中', 'rt-running'],
        queued: ['排队中', 'rt-running'],
      };
      const [lbl, cls] = map[conc] || [conc || '完成', 'rt-nodata'];
      if (stEl) { stEl.textContent = lbl; stEl.className = 'rt-status ' + cls; }
      txt(tmId, fmtBjTime(ts));
      if (lat.head_sha) txt(shaId, 'SHA ' + lat.head_sha.slice(0, 7));
    };
    bind('scan', 'scanStatus', 'scanRunTime', 'scanRunSha');
    bind('review', 'reviewStatus', 'reviewRunTime', 'reviewRunSha');
    bind('policy', 'policyStatus', 'policyRunTime', 'policyRunSha');
    bind('intraday', 'intradayStatus', 'intradayRunTime', 'intradayRunSha');
  });

  // -------------------- 3. Active Strategy & Paper Ledger (Tab 1) --------------------
  function renderSparkline(hist, eq) {
    const el = document.getElementById('momSparkChart');
    const metaEl = document.getElementById('momSparkMeta');
    if (!el) return;
    const BASE = 500000;
    let pts = (hist || []).filter(r => r && r.date && isFinite(Number(r.equity))).map(r => ({ d: String(r.date), v: Number(r.equity) }));
    if (!pts.length) pts = [{ d: '起始', v: BASE }, { d: '最新', v: eq || BASE }];
    if (pts.length === 1) pts = [{ d: '起始', v: BASE }, pts[0]];
    const W = 420, H = 68, px = 8, py = 8, pw = W - px * 2, ph = H - py * 2;
    const vals = pts.map(p => p.v);
    let mn = Math.min(...vals, BASE), mx = Math.max(...vals, BASE);
    const pad = Math.max((mx - mn) * 0.25, 2500);
    mn -= pad; mx += pad;
    const xOf = i => px + (pts.length > 1 ? (i / (pts.length - 1)) * pw : pw);
    const yOf = v => py + ph - ((v - mn) / (mx - mn)) * ph;
    const path = pts.map((p, i) => (i === 0 ? 'M' : 'L') + xOf(i).toFixed(1) + ',' + yOf(p.v).toFixed(1)).join(' ');
    const area = path + ` L${xOf(pts.length - 1).toFixed(1)},${H - py} L${xOf(0).toFixed(1)},${H - py} Z`;
    const baseY = yOf(BASE);
    const up = pts[pts.length - 1].v >= BASE;
    const stroke = up ? '#dc2626' : '#16a34a';
    const fill = up ? 'rgba(220,38,38,0.11)' : 'rgba(22,163,74,0.10)';
    const lx = xOf(pts.length - 1), ly = yOf(pts[pts.length - 1].v);
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:100%;display:block">
      <line x1="${px}" y1="${baseY.toFixed(1)}" x2="${W - px}" y2="${baseY.toFixed(1)}" stroke="#cbd5e1" stroke-width="1" stroke-dasharray="4 3"/>
      <path d="${area}" fill="${fill}"/><path d="${path}" fill="none" stroke="${stroke}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3.5" fill="${stroke}"/></svg>`;
    if (metaEl) {
      const r = (pts[pts.length - 1].v / BASE - 1) * 100;
      metaEl.textContent = `${pts[0].d} → ${pts[pts.length - 1].d} (${r >= 0 ? '+' : ''}${r.toFixed(2)}%)`;
    }
  }

  function renderStrategyView(d) {
    if (!d) return;
    const s = d.strategy || {}, p = d.portfolio || {}, sig = d.signals || {}, rt = d.runtime || {};
    const eq = Number(p.equity || 500000);

    txt('momStrategyName', s.id || 'A_DIVIDEND_DEF');
    if (s.architecture) txt('momStrategyDesc', `${s.architecture} · ${p.portfolio_id || 'CN-500000-001'}（1.0x 零杠杆）`);
    txt('updatedTag', '数据更新：' + (sig.asof_date || (rt.generated_at || '').slice(0, 10) || '—'));

    txt('momEquity', cny(eq));
    txt('momCash', cny(p.cash));
    txt('momPositions', p.positions_count ?? 0);
    txt('momRealized', signedCny(p.realized_pnl));
    const retEl = document.getElementById('momReturn');
    if (retEl) { retEl.textContent = pct(p.return_pct); retEl.className = chgCls(p.return_pct); }

    txt('momBacktestSharpe', s.backtest_sharpe !== null && s.backtest_sharpe !== undefined ? Number(s.backtest_sharpe).toFixed(3) : '—');
    txt('momStrategyReturn', s.backtest_return !== null && s.backtest_return !== undefined ? pct(s.backtest_return, 100) : '—');
    txt('momCalmar', s.calmar !== null && s.calmar !== undefined ? Number(s.calmar).toFixed(3) : '—');
    txt('momStrategyMaxDD', s.backtest_max_drawdown !== null && s.backtest_max_drawdown !== undefined ? pct(s.backtest_max_drawdown, 100) : '—');
    txt('momStrategyTarget', pct(s.max_drawdown_target ?? -0.20, 100));
    txt('momStrategyEffective', s.effective_date);
    txt('momLastSignal', s.last_signal_at);
    txt('momLastUpdate', fmtBjTime(p.last_update || rt.generated_at));

    const ageH = rt.generated_at ? (Date.now() - Date.parse(rt.generated_at)) / 3600000 : 0;
    const warnEl = document.getElementById('momStaleWarn');
    if (warnEl) warnEl.style.display = ageH > 72 ? 'block' : 'none';

    const activePending = (p.pending_orders || []).filter(o => o.status === 'PENDING_NEXT_OPEN');
    txt('momPending', activePending.length);

    const stkP = Number(d.stock_weight_pct || 0), etfP = Number(d.etf_weight_pct || 0), cashP = Number(d.cash_weight_pct || 0);
    const reg = String(d.regime || 'UNKNOWN');
    txt('momStrategyStatus', `${reg} · 个股 ${stkP}% / ETF ${etfP}% / 现金 ${cashP}%`);

    const regPill = document.getElementById('momRegimePill');
    if (regPill) {
      const isBull = /BULL/i.test(reg);
      const isWarn = /WARN|GUARD/i.test(reg);
      regPill.className = 'pill ' + (isBull ? (isWarn ? 'warn' : 'bull') : 'bear');
      regPill.textContent = isBull ? (isWarn ? '🟠 牛市风控预警 · ' + reg : '🟢 牛市进攻 · ' + reg) : '🛡️ 熊市避险防御 · ' + reg;
    }
    const bS = document.getElementById('momBarStk'), bE = document.getElementById('momBarEtf'), bC = document.getElementById('momBarCash');
    if (bS) bS.style.width = stkP + '%';
    if (bE) bE.style.width = etfP + '%';
    if (bC) bC.style.width = cashP + '%';
    const leg = document.getElementById('momAllocLegend');
    if (leg) {
      leg.innerHTML = `<span><i class="mom-dot" style="background:#2563eb"></i>A股个股 ${stkP.toFixed(1)}%</span>`
        + `<span><i class="mom-dot" style="background:#0ea5e9"></i>政策/避险 ETF ${etfP.toFixed(1)}%</span>`
        + `<span><i class="mom-dot" style="background:#10b981"></i>现金缓冲 ${cashP.toFixed(1)}%</span>`;
    }
    renderSparkline(p.history || [], eq);

    // 4-Light A-Share Trigger Dashboard
    const th = sig.thermometer || {};
    const sigEl = document.getElementById('momSignalsStrip');
    if (sigEl) {
      const isBull = !!sig.is_bull;
      const bp = sig.bench_vs_sma200_pct;
      const l1Val = (bp !== null && bp !== undefined) ? ((bp >= 0 ? '+' : '') + Number(bp).toFixed(2) + '%') : (isBull ? '年线上方' : '年线下方');
      const l1Sub = `沪深300ETF ¥${sig.bench_close ?? '-'} vs SMA200 ¥${sig.bench_sma200 ?? '-'}（±1.5% 滞后带防打脸）`;

      const pp = Number(sig.policy_pulse_score ?? th.policy_pulse_score ?? 50);
      const l2Cls = pp >= 60 ? 'ok' : (pp <= 40 ? 'danger' : 'warn');
      const topThemes = (sig.top_bull_themes || []).slice(0, 2).map(x => x.theme).join(' / ');
      const l2Sub = `${sig.policy_stance_zh || '政策中性'}${topThemes ? ' · 催化：' + topThemes : ''}`;

      const bStress = !!sig.bond_stress;
      const br63 = Number(th.bond_r63 || 0) * 100;
      const l3Cls = bStress ? 'warn' : 'ok';
      const l3Val = bStress ? '债市回调避让' : `十年国债 ${br63 >= 0 ? '+' : ''}${br63.toFixed(2)}%`;
      const l3Sub = bStress ? '十年国债跌破均线且63日转负：自动回避长债防杀估值' : '10Y/30Y国债趋势正常：可作为CTA核心稳压器';

      const tr = Number(th.turnover_ratio || 1.0);
      const l4Cls = (tr >= 0.85 && tr <= 1.50) ? 'ok' : (tr < 0.72 || tr > 1.75 ? 'danger' : 'warn');
      const l4Val = `量能 ${tr.toFixed(2)}x`;
      const l4Sub = tr > 1.5 ? '短线交投过热：警惕冲高回落' : (tr < 0.82 ? '量能萎缩：降低进攻仓位防阴跌' : '5日/60日成交额处于健康区间');

      sigEl.innerHTML =
        `<div class="mom-light ${isBull ? 'ok' : 'alert'}"><div class="ml-top"><span>🚦 沪深300年线开关</span><span>${isBull ? '🟢 牛市' : '🛡️ 熊市'}</span></div><div class="ml-val">${esc(l1Val)}</div><div class="ml-sub">${esc(l1Sub)}</div></div>`
        + `<div class="mom-light ${l2Cls}"><div class="ml-top"><span>🏛️ 政策面脉冲开关</span><span>${pp >= 60 ? '🔥 偏暖' : (pp <= 40 ? '⚠️ 偏紧' : '⚪ 中性')}</span></div><div class="ml-val">${pp.toFixed(1)} / 100</div><div class="ml-sub">${esc(l2Sub)}</div></div>`
        + `<div class="mom-light ${l3Cls}"><div class="ml-top"><span>🏦 国债与利率环境</span><span>${bStress ? '🟠 避长债' : '🟢 正常'}</span></div><div class="ml-val">${esc(l3Val)}</div><div class="ml-sub">${esc(l3Sub)}</div></div>`
        + `<div class="mom-light ${l4Cls}"><div class="ml-top"><span>💧 全A成交量能热度</span><span>${l4Cls === 'ok' ? '🟢 健康' : '🟡 谨慎'}</span></div><div class="ml-val">${esc(l4Val)}</div><div class="ml-sub">${esc(l4Sub)}</div></div>`;
    }

    // 6-Factor Risk & Policy Thermometer
    const thEl = document.getElementById('momThermometerBox');
    if (thEl && th.score_100 !== undefined && th.score_100 !== null) {
      const sc = Math.max(0, Math.min(100, Number(th.score_100)));
      const gearMap = {
        CALM_BULL_OFFENSE: { lbl: '🟢 低波/政策进攻档 (CTA 20-35%)', bg: '#dcfce7', fg: '#166534', bd: '#86efac' },
        BALANCED_BULL: { lbl: '🔵 均衡牛市档 (CTA 30-50%)', bg: '#dbeafe', fg: '#1e40af', bd: '#93c5fd' },
        TOP_WARNING: { lbl: '🟠 顶部预警档 (CTA 自动抬升防守)', bg: '#ffedd5', fg: '#9a3412', bd: '#fdba74' },
        BEAR_DEFENSIVE: { lbl: '🛡️ 熊市防御档 (100% 国债/黄金/红利)', bg: '#fee2e2', fg: '#991b1b', bd: '#fca5a5' },
      };
      const gm = gearMap[th.gear] || { lbl: th.gear || '—', bg: '#f1f5f9', fg: '#334155', bd: '#cbd5e1' };
      const fCard = (t, v, sub, alert) =>
        `<div style="padding:8px 10px;border-radius:9px;border:1px solid ${alert ? '#fca5a5' : '#e2e8f0'};background:${alert ? '#fef2f2' : '#f8fafc'}">`
        + `<div style="font-size:10.5px;color:#64748b;display:flex;justify-content:space-between"><span>${esc(t)}</span>${alert ? '<strong style="color:#dc2626">预警</strong>' : ''}</div>`
        + `<div style="font-size:14px;font-weight:800;color:${alert ? '#b91c1c' : '#0f172a'};margin-top:2px" class="num">${esc(v)}</div>`
        + `<div style="font-size:10.5px;color:#64748b;margin-top:2px">${esc(sub)}</div></div>`;

      const b50 = (Number(th.breadth50 || 0.5) * 100).toFixed(1) + '%';
      const nhnl = Number(th.nh_nl_ema10 || 0) * 100;
      const tr = Number(th.turnover_ratio || 1).toFixed(2) + 'x';
      const defR = Number(th.def_rot63 || 0) * 100;
      const br63 = Number(th.bond_r63 || 0) * 100;
      const impC = Number(th.implied_corr_10d || 0.28);
      const pp = Number(th.policy_pulse_score || 50);

      thEl.innerHTML = `<div style="border:1px solid #e2e8f0;border-radius:12px;padding:12px 14px;background:#fff">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px">
          <div><strong style="font-size:13px">🌡️ A股 6因子牛熊与政策风险温度计 + 隐含相关性危机门</strong> <span style="font-size:11px;color:#64748b">（0 极度健康 → 100 极端风险 · 实时驱动仓位配比）</span></div>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <span style="font-size:18px;font-weight:900;color:${sc >= 60 ? '#dc2626' : (sc < 36 ? '#16a34a' : '#1d4ed8')}" class="num">${sc.toFixed(1)} <span style="font-size:11px;font-weight:600;color:#64748b">/ 100</span></span>
            <span style="padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:700;background:${gm.bg};color:${gm.fg};border:1px solid ${gm.bd}">${esc(gm.lbl)}</span>
          </div>
        </div>
        <div style="position:relative;height:10px;border-radius:999px;background:linear-gradient(90deg,#10b981 0%,#38bdf8 34%,#f59e0b 62%,#ef4444 100%);margin:4px 0 11px">
          <div style="position:absolute;top:-3px;left:calc(${sc.toFixed(1)}% - 7px);width:14px;height:16px;border-radius:4px;background:#0f172a;border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.35)"></div>
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px">
          ${fCard('内部广度 Breadth50', b50, `新高-新低 ${nhnl >= 0 ? '+' : ''}${nhnl.toFixed(1)}%`, Number(th.breadth50 || 0.5) < 0.38)}
          ${fCard('成交量能热度', tr, '近5日 / 60日均量比', Number(th.turnover_ratio || 1) < 0.72 || Number(th.turnover_ratio || 1) > 1.75)}
          ${fCard('防御板块轮动', (defR >= 0 ? '+' : '') + defR.toFixed(2) + '%', '红利低波 vs 创业板 63日', defR > 6.0)}
          ${fCard('10Y国债ETF趋势', (br63 >= 0 ? '+' : '') + br63.toFixed(2) + '%', th.bond_stress ? '跌破均线·触发避长债' : '利率稳健无压力', !!th.bond_stress)}
          ${fCard('隐含平均相关性', impC.toFixed(3), th.corr_gate_active ? '已触发 >0.45 危机防守' : 'Pollet-Wilson 阈值 0.45', !!th.corr_gate_active)}
          ${fCard('政策脉冲得分', pp.toFixed(1) + ' / 100', sig.policy_stance_zh || '中性', pp <= 36)}
        </div>
      </div>`;
    }

    // Risk Budget & Industry Exposure
    const riskEl = document.getElementById('momRiskBudget');
    if (riskEl) {
      const maxStk = Number(sig.max_single_stock_pct || 0), maxSec = Number(sig.max_sector_pct || 0);
      const secObj = sig.sector_weights_pct || {};
      const secKeys = Object.keys(secObj);
      let html = `<div class="mom-risk-item"><div style="display:flex;justify-content:space-between"><span>最大单股占比</span><strong>${maxStk.toFixed(1)}% / 10%</strong></div><div class="mom-risk-bar"><div class="mom-risk-fill" style="width:${Math.min(100, maxStk * 10).toFixed(1)}%"></div></div></div>`
        + `<div class="mom-risk-item"><div style="display:flex;justify-content:space-between"><span>最大政策行业占比</span><strong>${maxSec.toFixed(1)}% / 25%</strong></div><div class="mom-risk-bar"><div class="mom-risk-fill" style="width:${Math.min(100, maxSec * 4).toFixed(1)}%"></div></div></div>`
        + `<div class="mom-risk-item"><div style="display:flex;justify-content:space-between"><span>总投资敞口</span><strong>${(stkP + etfP).toFixed(1)}% / 98%</strong></div><div class="mom-risk-bar"><div class="mom-risk-fill" style="width:${Math.min(100, (stkP + etfP) / 0.98).toFixed(1)}%;background:linear-gradient(90deg,#10b981,#0ea5e9)"></div></div></div>`;
      secKeys.slice(0, 5).forEach(sec => {
        const sw = Number(secObj[sec] || 0);
        html += `<div class="mom-risk-item"><div style="display:flex;justify-content:space-between"><span>${esc(sec)}</span><strong>${sw.toFixed(1)}% / 25%</strong></div><div class="mom-risk-bar"><div class="mom-risk-fill" style="width:${Math.min(100, sw * 4).toFixed(1)}%"></div></div></div>`;
      });
      riskEl.innerHTML = `<div class="mom-risk-box"><div class="mom-box-h" style="margin-bottom:4px"><strong>🛡️ 实时风控预算与行业敞口</strong><span style="font-size:12px;color:#64748b">${secKeys.length ? ('覆盖 ' + secKeys.length + ' 个政策主线行业') : '当前 0% 个股 · 全仓避险 ETF 防御中'}</span></div><div class="mom-risk-grid">${html}</div></div>`;
    }

    // Prominent A-Share Paper Account Live Status Card (mirroring US Alpaca Paper visual clarity)
    const paperCardEl = document.getElementById('cnPaperCardWrap');
    if (paperCardEl) {
      const posList = p.positions || [];
      const mvSum = posList.reduce((acc, x) => acc + Number(x.market_value || 0), 0);
      const upnlSum = posList.reduce((acc, x) => acc + Number(x.unrealized_pnl || 0), 0);
      const invPct = eq > 0 ? (mvSum / eq * 100) : 0;
      const intra = rt.intraday_refreshed_at ? fmtBjTime(rt.intraday_refreshed_at) : fmtBjTime(p.last_update || rt.generated_at);
      const livePill = rt.intraday_refreshed_at
        ? `<span style="padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700;background:#dcfce7;color:#166534;border:1px solid #86efac">● 盘中15m实时盯市 · ${esc(intra)}</span>`
        : `<span style="padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700;background:#eff6ff;color:#1e40af;border:1px solid #bfdbfe">● 盘后净值对账 · ${esc(intra)}</span>`;
      const kBox = (lbl, val, sub, clsName) =>
        `<div style="padding:9px 11px;border-radius:10px;background:#fff;border:1px solid #e2e8f0">`
        + `<div style="font-size:11px;color:#64748b;font-weight:600">${esc(lbl)}</div>`
        + `<div style="font-size:15.5px;font-weight:800;margin-top:2px" class="num ${clsName || ''}">${val}</div>`
        + `<div style="font-size:11px;color:#64748b;margin-top:2px">${sub}</div></div>`;
      const pillarBucket = (x) => {
        const tk = String(x.ticker || '').toUpperCase();
        if (!x.is_etf) return ['A股精选龙头个股', '#dc2626'];
        if (['511090.SH', '511260.SH', '511010.SH', '511990.SH'].includes(tk)) return ['久期中国国债盾', '#0284c7'];
        if (['513100.SH', '513110.SH', '513300.SH', '159941.SZ', '513500.SH', '513650.SH', '159655.SZ', '513030.SH', '513520.SH'].includes(tk)) return ['全球场内QDII', '#7c3aed'];
        if (['512890.SH', '515080.SH', '510880.SH'].includes(tk)) return ['A股红利低波', '#059669'];
        if (['518880.SH'].includes(tk)) return ['黄金货币对冲', '#d97706'];
        if (['159985.SZ', '159980.SZ', '159981.SZ'].includes(tk)) return ['抗通胀商品', '#ea580c'];
        return ['行业/主题卫星', '#0e7490'];
      };
      const pMap = new Map();
      posList.forEach(x => {
        const [pName, pCol] = pillarBucket(x);
        const cur = pMap.get(pName) || { name: pName, color: pCol, pct: 0, cnt: 0 };
        cur.pct += Number(x.weight_pct || 0);
        cur.cnt += 1;
        pMap.set(pName, cur);
      });
      if (100 - invPct > 0.5) pMap.set('现金缓冲', { name: '现金缓冲', color: '#94a3b8', pct: Math.max(0, 100 - invPct), cnt: 0 });
      const pArr = [...pMap.values()].sort((a, b) => b.pct - a.pct);
      const pillarHtml = pArr.length ? (
        `<div style="margin:8px 0 9px;padding:9px 11px;border-radius:10px;background:#fff;border:1px solid #e2e8f0">`
        + `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;font-size:11.5px"><strong style="color:#0f172a">🏛️ 组合正交支柱实时配比（${esc(s.id || 'A_DIVIDEND_DEF')}）</strong><span style="color:#64748b">实盘盯市占比</span></div>`
        + `<div style="display:flex;height:10px;border-radius:999px;overflow:hidden;background:#f1f5f9;margin-bottom:7px">${pArr.map(it => `<div style="width:${it.pct.toFixed(1)}%;background:${it.color}" title="${esc(it.name)} ${it.pct.toFixed(1)}%"></div>`).join('')}</div>`
        + `<div style="display:flex;flex-wrap:wrap;gap:6px 12px;font-size:11.5px;color:#334155">${pArr.map(it => `<span><i style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${it.color};margin-right:4px"></i>${esc(it.name)} <strong>${it.pct.toFixed(1)}%</strong></span>`).join('')}</div></div>`
      ) : '';
      const premList = d.etf_premiums || [];
      const bestPicks = d.qdii_best_picks || [];
      const qNotes = [...(sig.qdii_guardrail_notes || []), ...(sig.lot_filter_notes || [])];
      const highPrems = premList.filter(x => x.alert_level === 'red' || x.alert_level === 'warn');
      const bestHtml = bestPicks.length ? (
        `<div style="margin-top:7px;padding-top:6px;border-top:1px dashed #e2e8f0;display:flex;flex-wrap:wrap;gap:6px 12px;font-size:11px;color:#334155">`
        + bestPicks.map(bp => {
          const tag = bp.all_bubble
            ? `<span style="color:#b91c1c;font-weight:700">全系≥+8%拦截新买</span>`
            : `<span style="color:#166534;font-weight:700">自动择优省 ${bp.spread_pct}%</span>`;
          return `<span>⚖️ <strong>${esc(bp.group)}</strong> 最低溢价：<code>${esc(bp.cheapest_ticker)}</code> ${esc(bp.cheapest_name)} (<strong>+${Number(bp.cheapest_premium_pct).toFixed(2)}%</strong> vs 最高 ${esc(bp.priciest_ticker)} +${Number(bp.priciest_premium_pct).toFixed(2)}%) · ${tag}</span>`;
        }).join('') + `</div>`
      ) : '';
      const qNoteHtml = qNotes.length
        ? `<div style="margin-top:6px;font-size:11px;color:#b45309;font-weight:600">${qNotes.map(n => '🛡️ ' + esc(n)).join('<br>')}</div>`
        : '';
      const premHtml = premList.length ? (
        `<div style="margin:8px 0 9px;padding:9px 11px;border-radius:10px;background:#fff;border:1px solid ${highPrems.length ? '#fca5a5' : '#e2e8f0'}">`
        + `<div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:6px;font-size:11.5px">`
        + `<strong style="color:#0f172a">🛡️ 场内 ETF / QDII 实时溢价率与低溢价比价护栏（&gt;4%自动换低溢价 · &gt;8%拦截新买）</strong>`
        + `<span style="color:${highPrems.length ? '#dc2626' : '#166534'};font-weight:700">${highPrems.length ? ('⚠️ 检测到 ' + highPrems.length + ' 只高溢价 ETF') : '✅ 全部持仓 ETF 溢价率正常'}</span></div>`
        + `<div style="display:flex;flex-wrap:wrap;gap:6px">`
        + premList.slice(0, 12).map(x => {
          const pv = Number(x.premium_pct || 0);
          const bg = x.alert_level === 'red' ? '#fef2f2' : (x.alert_level === 'warn' ? '#fffbeb' : '#f8fafc');
          const bd = x.alert_level === 'red' ? '#fca5a5' : (x.alert_level === 'warn' ? '#fcd34d' : '#e2e8f0');
          const fg = x.alert_level === 'red' ? '#b91c1c' : (x.alert_level === 'warn' ? '#b45309' : '#334155');
          const subTag = x.sub_status && /暂停|限制/.test(x.sub_status) ? ` · ${x.sub_status}` : '';
          return `<span style="display:inline-flex;align-items:center;gap:4px;padding:3px 8px;border-radius:7px;background:${bg};border:1px solid ${bd};color:${fg};font-size:11px;font-weight:650" title="现价 ¥${x.market_price} vs 净值 ¥${x.nav} (${x.nav_date})">${esc(x.name)} <strong>${pv >= 0 ? '+' : ''}${pv.toFixed(2)}%</strong><span style="font-weight:500;opacity:.85">${esc(subTag)}</span></span>`;
        }).join('') + `</div>${bestHtml}${qNoteHtml}</div>`
      ) : '';
      paperCardEl.innerHTML = `<div style="border:1.5px solid #bfdbfe;border-radius:13px;padding:13px 15px;background:linear-gradient(135deg,#f8fbff 0%,#f0fdf4 100%)">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px">
          <div>
            <strong style="font-size:14px;color:#0f172a">🏦 A股高保真模拟盘实况 · ${esc(p.portfolio_id || 'CN-500000-001')}</strong>
            <span style="font-size:11.5px;color:#475569;margin-left:6px">策略 ${esc(s.id || 'A_DIVIDEND_DEF')} · 1.0x 零杠杆 · 100股整数手</span>
          </div>
          ${livePill}
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:8px;margin-bottom:6px">
          ${kBox('模拟账户总净值', cny(eq), `本金 ¥500,000 · 累计 <strong class="${chgCls(p.return_pct)}">${pct(p.return_pct)}</strong>`)}
          ${kBox('当前持仓市值', cny(mvSum), `总仓位 <strong>${invPct.toFixed(1)}%</strong> · 持仓 <strong>${posList.length}</strong> 只`)}
          ${kBox('持仓浮动盈亏', signedCny(upnlSum), `已实现 ${signedCny(p.realized_pnl)} · 成交 ${(p.transactions || []).length} 笔`, chgCls(upnlSum))}
          ${kBox('可用现金余额', cny(p.cash), `待执行挂单 <strong>${activePending.length}</strong> 笔 · 现金占比 ${(100 - invPct).toFixed(1)}%`)}
        </div>
        ${pillarHtml}
        ${premHtml}
        <div style="display:flex;gap:8px;flex-wrap:wrap;font-size:11px;color:#334155">
          <span style="padding:2px 8px;border-radius:6px;background:#fff;border:1px solid #e2e8f0">✅ 因果 T+1 次日开盘价成交</span>
          <span style="padding:2px 8px;border-radius:6px;background:#fff;border:1px solid #e2e8f0">✅ 100股整数手 + 涨跌停拦截</span>
          <span style="padding:2px 8px;border-radius:6px;background:#fff;border:1px solid #e2e8f0">✅ 印花税 0.05% + 佣金万2.5 + 15bps滑点</span>
          <span style="padding:2px 8px;border-radius:6px;background:#fff;border:1px solid #e2e8f0">✅ 盘中每15分钟腾讯行情自动盯市</span>
        </div>
      </div>`;
    }

    // Pending Orders
    const ordEl = document.getElementById('momOrdersWrap');
    if (ordEl) {
      if (activePending.length) {
        const nextDate = activePending[0].eligible_execution_date || '下个交易日';
        const banner = `<div class="mom-banner">⏱️ 待执行挂单已就绪：将于 <strong>${esc(nextDate)} A股 09:30 开盘价</strong> 自动模拟成交（含100股整数手、涨跌停拦截与印花税/佣金滑点，15:35 盘后复盘入账）</div>`;
        const rows = activePending.map(o => {
          const w = Number(o.target_weight || 0), wp = w * 100;
          const ref = o.reference_price ? Number(o.reference_price) : null;
          const est = (o.shares && ref) ? cny(Number(o.shares) * ref) : '—';
          return `<tr><td>${sideBadge(o.side)}</td><td><strong>${esc(o.ticker)}</strong> <span style="color:#64748b">${esc(o.name || '')}</span></td><td>${Number(o.shares || 0).toLocaleString()} 股</td><td>${w > 0 ? `<div class="wbar"><strong>${wp.toFixed(1)}%</strong><div class="wbar-t"><div class="wbar-f" style="width:${Math.min(100, wp).toFixed(1)}%"></div></div></div>` : '<strong>清仓</strong>'}</td><td><strong>${est}</strong></td><td>${ref !== null ? '¥' + ref.toFixed(3) : '—'}</td><td style="color:#1d4ed8;font-weight:600">${esc(o.eligible_execution_date || '—')} 开盘</td><td style="color:#64748b">${esc(o.reason || '—')}</td></tr>`;
        }).join('');
        ordEl.innerHTML = banner + tblShell(`待成交买卖挂单 (${activePending.length} 笔)`, '严格因果 T+1 次日开盘执行 · 无未来函数', ['方向', '标的', '委托股数', '目标权重', '预计金额', '参考价', '执行窗口', '策略依据'], rows);
      } else {
        ordEl.innerHTML = '<div style="font-size:12px;color:#64748b;padding:9px 12px;background:#f8fafc;border-radius:10px;border:1px solid rgba(15,23,42,.06);margin-top:10px">当前无待成交挂单（月末收盘调仓、个股移动止损或熊市 3 日确认清仓时自动生成）。</div>';
      }
    }

    // Open Positions
    const posEl = document.getElementById('momPositionsWrap');
    if (posEl) {
      const pos = p.positions || [];
      if (pos.length) {
        const rows = pos.map(x => {
          const sp = x.stop_price && Number(x.stop_price) > 0 ? '¥' + Number(x.stop_price).toFixed(2) : '<span style="color:#64748b">ETF免止损</span>';
          return `<tr><td><strong>${esc(x.ticker)}</strong> <span style="color:#64748b">${esc(x.name || '')}</span></td><td><span class="pill neutral">${esc(x.industry || (x.is_etf ? 'ETF' : 'A股'))}</span></td><td>${Number(x.shares || 0).toLocaleString()}</td><td>¥${Number(x.entry_price || 0).toFixed(3)}</td><td><strong>¥${Number(x.last_price || 0).toFixed(3)}</strong></td><td>${sp}</td><td>${cny(x.market_value)}</td><td><div class="wbar"><strong>${Number(x.weight_pct || 0).toFixed(1)}%</strong><div class="wbar-t"><div class="wbar-f" style="width:${Math.min(100, Number(x.weight_pct || 0)).toFixed(1)}%"></div></div></div></td><td class="${chgCls(x.unrealized_pnl)}" style="font-weight:700">${signedCny(x.unrealized_pnl)} (${pct(x.unrealized_pnl_pct)})</td></tr>`;
        }).join('');
        posEl.innerHTML = tblShell(`当前模拟持仓 (${pos.length} 只)`, '红涨绿跌 · 浏览器实时直连腾讯交易所行情盯市', ['标的', '主线/类型', '股数', '成本价', '最新价', '移动止损', '市值', '权重', '未实现盈亏'], rows);
      } else {
        posEl.innerHTML = '<div style="font-size:12px;color:#64748b;padding:9px 12px;background:#f8fafc;border-radius:10px;border:1px solid rgba(15,23,42,.06);margin-top:10px">当前空仓等待首轮 T+1 开盘建仓成交。</div>';
      }
    }

    // Recent Transactions
    const txnEl = document.getElementById('momTxnsWrap');
    if (txnEl) {
      const txns = p.transactions || [];
      if (txns.length) {
        const rows = txns.slice(0, 15).map(t =>
          `<tr><td>${esc(t.date)}</td><td>${sideBadge(t.side)}</td><td><strong>${esc(t.ticker)}</strong> <span style="color:#64748b">${esc(t.name || '')}</span></td><td>${Number(t.shares || 0).toLocaleString()}</td><td>¥${Number(t.price || 0).toFixed(3)}</td><td>${cny(t.gross_amount)}</td><td>${cny(t.fee)}</td><td class="${chgCls(t.realized_pnl)}" style="font-weight:700">${t.side === 'SELL' ? signedCny(t.realized_pnl) : '—'}</td><td style="color:#64748b">${esc(t.reason || '—')}</td></tr>`
        ).join('');
        txnEl.innerHTML = tblShell(`最近成交记录 (近 ${Math.min(15, txns.length)} 笔)`, '含佣金万2.5 + 股票卖出印花税0.05% + 15bps滑点', ['成交日', '方向', '标的', '股数', '成交价', '成交额', '税费', '已实现盈亏', '依据'], rows);
      }
    }
  }

  function liveSyncHoldingsFromTencent(d) {
    const pos = (d && d.portfolio && d.portfolio.positions) || [];
    if (!pos.length) return;
    const pairs = pos.map(x => {
      const sp = String(x.ticker || '').toUpperCase().split('.');
      if (sp.length !== 2) return null;
      const pfx = sp[1] === 'SH' ? 'sh' : (sp[1] === 'BJ' ? 'bj' : 'sz');
      return { x, sym: pfx + sp[0] };
    }).filter(Boolean);
    if (!pairs.length) return;
    const sc = document.createElement('script');
    sc.charset = 'gbk';
    sc.async = true;
    sc.src = 'https://qt.gtimg.cn/q=' + pairs.map(it => it.sym).join(',') + '&_=' + Date.now();
    sc.onload = () => {
      if (sc.parentNode) sc.parentNode.removeChild(sc);
      let updated = false;
      let latestTime = '';
      for (const { x, sym } of pairs) {
        const raw = window['v_' + sym];
        if (typeof raw !== 'string' || !raw.includes('~')) continue;
        const parts = raw.split('~');
        const px = Number(parts[3]);
        if (!isFinite(px) || px <= 0) continue;
        x.last_price = Number(px.toFixed(4));
        const sh = Number(x.shares || 0);
        const ep = Number(x.entry_price || 0);
        x.market_value = Number((sh * px).toFixed(2));
        x.unrealized_pnl = Number(((px - ep) * sh).toFixed(2));
        x.unrealized_pnl_pct = ep > 0 ? Number(((px / ep - 1) * 100).toFixed(2)) : 0;
        if (parts[30] && parts[30].length >= 14) {
          const t = parts[30];
          latestTime = `${t.slice(0, 4)}-${t.slice(4, 6)}-${t.slice(6, 8)} ${t.slice(8, 10)}:${t.slice(10, 12)}:${t.slice(12, 14)}`;
        }
        updated = true;
      }
      if (!updated) return;
      const p = d.portfolio;
      const cash = Number(p.cash || 0);
      const mvSum = pos.reduce((a, x) => a + Number(x.market_value || 0), 0);
      const newEq = Number((cash + mvSum).toFixed(2));
      p.equity = newEq;
      p.return_pct = Number(((newEq / 500000 - 1) * 100).toFixed(2));
      pos.forEach(x => { x.weight_pct = newEq > 0 ? Number((Number(x.market_value || 0) / newEq * 100).toFixed(2)) : 0; });
      const stkMv = pos.filter(x => !x.is_etf).reduce((a, x) => a + Number(x.market_value || 0), 0);
      const etfMv = pos.filter(x => x.is_etf).reduce((a, x) => a + Number(x.market_value || 0), 0);
      d.stock_weight_pct = newEq > 0 ? Number((stkMv / newEq * 100).toFixed(1)) : 0;
      d.etf_weight_pct = newEq > 0 ? Number((etfMv / newEq * 100).toFixed(1)) : 0;
      d.cash_weight_pct = Number(Math.max(0, 100 - d.stock_weight_pct - d.etf_weight_pct).toFixed(1));
      d.runtime = d.runtime || {};
      d.runtime.intraday_quote_time = (latestTime || '实时') + ' (腾讯直连)';
      renderStrategyView(d);
    };
    sc.onerror = () => { if (sc.parentNode) sc.parentNode.removeChild(sc); };
    document.head.appendChild(sc);
  }

  fetchJson('./dashboard/data/a_strategy.json').then(d => {
    if (!d) return;
    renderStrategyView(d);
    liveSyncHoldingsFromTencent(d);
  });

  // Weekly Digest, Dividend Shield & Legacy Archive
  fetchJson('./dashboard/data/dividends_cn.json').then(dv => {
    const el = document.getElementById('divShieldBanner');
    if (!el || !dv) return;
    const evs = dv.events || [];
    const exempt = Number(dv.ex_div_cash_exempt_cny || 0);
    if (!evs.length) {
      el.innerHTML = `<div style="padding:8px 12px;border-radius:10px;background:#f0fdf4;border:1px solid #bbf7d0;font-size:12px;color:#166534;display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px"><span>🛡️ <strong>除权除息护盾已就绪</strong>：已监控 ${dv.tracked_stock_count || 0} 只实持 A 股分红送转公告，当前无临近除权除息事件（在途免熔断现金 ¥0.00）。</span><span style="opacity:.8">${esc(dv.source || '')}</span></div>`;
      return;
    }
    const itemsHtml = evs.slice(0, 6).map(e =>
      `<span class="pill ${e.in_transit_exempt ? 'policy-s' : 'policy-b'}" style="margin-right:6px;margin-top:4px">${esc(e.name)}(${esc(e.ticker)}) · 每10股派¥${e.cash_per_10}${e.bonus_per_10 > 0 ? '+送转' + e.bonus_per_10 : ''} · 除息日 ${esc(e.ex_dividend_date || '待定')} · ${esc(e.status_zh)} (预计¥${e.expected_cash_cny})</span>`
    ).join('');
    el.innerHTML = `<div style="padding:10px 13px;border-radius:10px;background:#fffbeb;border:1px solid #fcd34d;font-size:12px;color:#92400e">
      <div><strong>🛡️ 持仓在途分红 / 除权除息护盾（检测到 ${evs.length} 条 · 净值熔断已豁免在途现金 ¥${exempt.toFixed(2)}）</strong></div>
      <div style="margin-top:4px;display:flex;flex-wrap:wrap">${itemsHtml}</div>
    </div>`;
  });

  fetchJson('./dashboard/data/weekly_digest_cn.json').then(wd => {
    const el = document.getElementById('momWeeklyDigestBox');
    if (!el || !wd || !wd.headline_zh) return;
    el.innerHTML = `<div style="padding:10px 13px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;font-size:12.5px;color:#334155"><strong>📌 最新投研周报摘要：</strong>${esc(wd.headline_zh)}</div>`;
  });

  fetchJson('./dashboard/data/attribution_cn.json').then(at => {
    const el = document.getElementById('legacyArchiveBody');
    if (!el || !at || !at.legacy_archive) return;
    const lg = at.legacy_archive;
    if (!lg.rows) { el.textContent = '无历史旧版记录。'; return; }
    const tagStr = Object.entries(lg.top_tags || {}).map(([k, v]) => `${k}: ${v}条`).join(' · ');
    el.innerHTML = `已只读归档原 <code>trade_history.csv</code> 共 <strong>${lg.rows}</strong> 条历史记录（时间跨度 ${esc(lg.date_min || '—')} 至 ${esc(lg.date_max || '—')}）。主要标签分布：${esc(tagStr || '—')}。新系统 <code>CN-500000-001</code> 账本与旧版完全隔离，互不覆盖。`;
  });

  // -------------------- 4. Shadow Race (Tab 2 + Tab 1 Preview) --------------------
  const RACE_COLORS = {
    A21_MATH_ENTROPY_COPULA: '#0891b2',
    A21_MATH_KALMAN_MAHAL: '#db2777',
    A21_MATH_HMM3_SHIELD: '#65a30d',
    A21_PIT_PEAD_CN: '#f97316',
    A20_STK_BARBELL_75: '#e11d48',
    A20_STK_DIV_PURE98: '#c026d3',
    A20_STK_ALLWEATHER_55: '#4f46e5',
    A19_GLB6_M2_APEX: '#dc2626',
    A19_GLB5_ETF_M2: '#d97706',
    A19_GLB6_TURBO_M2: '#9333ea',
    A18_GLB_SOFT_ERC: '#047857',
    A18_GLB_HIGH_CAGR: '#b91c1c',
    A18_DOM_SOFT_ETF: '#0e7490',
    A18_GLB_CH4_APEX: '#6d28d9',
    A17_DOM_HRP_PIT: '#059669',
    A17_GLB_HRP_ETF: '#0f766e',
    A17_GLB_HRP_PIT: '#15803d',
    A16_POLICY_THERM: '#2563eb',
    A16_THERM_CN: '#0284c7',
    A15_APEX_CN: '#7c3aed',
    A15_GROWTH_CN: '#10b981',
    A16_SHIELD_CN: '#be123c',
    A16_GLOBAL_QDII: '#eab308',
    A_POLICY_ETF: '#ea580c',
    A_DIVIDEND_DEF: '#0d9488',
    A_BARBELL_CN: '#8b5cf6',
    A_DUAL_MOM_CN: '#f59e0b',
    A_QUALITY_LOWVOL: '#ec4899',
    A_CSI300_ANCHOR: '#64748b',
    CSI300: '#dc2626',
  };

  fetchJson('./dashboard/data/shadow_race_cn.json').then(r => {
    if (!r || !r.strategies) return;
    const bench = r.benchmark || {};
    txt('embRaceMeta', `截至 ${r.asof_date || '—'} · ${r.stock_universe_count || 0} 只A股 + ${r.etf_universe_count || 0} 只ETF · 沪深300ETF 年内 ${pct(bench.ytd_return_pct)} (最大回撤 ${pct(bench.ytd_mdd_pct)})`);

    // Populate Tab 1 preview chips
    const prevEl = document.getElementById('labLivePreview');
    if (prevEl) {
      const picks = ['A_DIVIDEND_DEF', 'A20_STK_ALLWEATHER_55', 'A19_GLB6_M2_APEX', 'A18_GLB_SOFT_ERC'];
      const byId = Object.fromEntries(r.strategies.map(s => [s.id, s]));
      const chips = picks.map(id => byId[id]).filter(Boolean).map((s, i) =>
        `<div class="lab-chip ${i === 0 ? 'win' : ''}">${esc(s.id)}<strong class="${chgCls(s.ytd_return_pct)}">${pct(s.ytd_return_pct)}</strong> <span style="color:#64748b">(9.5年夏普 ${s.bt_sharpe !== undefined ? Number(s.bt_sharpe).toFixed(2) : '—'} · YTD ${Number(s.ytd_sharpe || 0).toFixed(2)})</span></div>`
      );
      chips.push(`<div class="lab-chip">沪深300ETF<strong class="${chgCls(bench.ytd_return_pct)}">${pct(bench.ytd_return_pct)}</strong></div>`);
      prevEl.innerHTML = chips.join('');
    }

    // Table
    const rowsEl = document.getElementById('embRaceRows');
    if (rowsEl) {
      const actRaceId = r.active_strategy_id || 'A_DIVIDEND_DEF';
      rowsEl.innerHTML = r.strategies.map((s, idx) => {
        const top = (s.top_holdings || []).slice(0, 4).map(h => `${h.name || h.ticker} ${h.weight_pct}%`).join(', ');
        const tag = s.id === actRaceId ? ' <span class="pill bull">活跃主策略</span>'
          : (s.id === 'A19_GLB6_M2_APEX' ? ' <span class="pill policy-b">Round5观察池</span>'
          : (s.id === 'A_CSI300_ANCHOR' ? ' <span class="pill neutral">基准</span>' : ''));
        const btSh = s.bt_sharpe !== undefined && s.bt_sharpe !== null ? Number(s.bt_sharpe).toFixed(3) : '—';
        const ytdSh = Number(s.ytd_sharpe || 0).toFixed(3);
        const btMd = s.bt_mdd_pct !== undefined && s.bt_mdd_pct !== null ? Number(s.bt_mdd_pct).toFixed(1) + '%' : '—';
        const ytdMd = Number(s.ytd_mdd_pct || 0).toFixed(1) + '%';
        return `<tr class="${s.id === actRaceId ? 'row-hl' : ''}"><td><strong>${idx === 0 ? '🏆 ' : ''}${esc(s.id)}</strong>${tag}</td><td style="color:#64748b;white-space:normal;min-width:190px">${esc(s.role || '')}</td><td><span class="pill ${/BULL|ON|ALL/i.test(s.regime) ? 'bull' : 'bear'}">${esc(s.regime || '')}</span></td><td style="text-align:right;font-weight:700" class="${chgCls(s.ytd_return_pct)}">${pct(s.ytd_return_pct)}</td><td style="text-align:right"><strong style="color:${Number(s.bt_sharpe || 0) >= 1 ? '#dc2626' : '#0f172a'}">${btSh}</strong> <span style="color:#64748b;font-size:11px">/ ${ytdSh}</span></td><td style="text-align:right">${btMd} <span style="color:#64748b;font-size:11px">/ ${ytdMd}</span></td><td style="text-align:right">${s.stock_weight_pct}% / ${s.etf_weight_pct}% / ${s.cash_weight_pct}%</td><td style="color:#475569;white-space:normal;min-width:200px">${esc(top || '—')}</td></tr>`;
      }).join('');
    }

    // Interactive SVG Chart (supports 9.2Y Full Cycle with China M2 Benchmark + YTD Live toggle!)
    // Core visible set includes active A_DIVIDEND_DEF + A20/A19/A18 + A21 Math Trinity
    const coreSet = new Set(['A_DIVIDEND_DEF', 'A20_STK_ALLWEATHER_55', 'A19_GLB6_M2_APEX', 'A18_GLB_SOFT_ERC', 'A21_MATH_ENTROPY_COPULA', 'A21_PIT_PEAD_CN', 'CSI300', 'CN_M2']);
    const BASE = Number(r.initial_capital || 500000);
    const has9y = r.strategies.some(s => s.bt_nav_points && s.bt_nav_points.length > 5);
    let span = has9y ? '9y' : 'ytd', mode = 'pct', geom = null, series = [], allDates = [];
    let vis = new Set(coreSet);
    const pillsEl = document.getElementById('embPills'), svg = document.getElementById('embSvg'), stage = document.getElementById('embStage'), tip = document.getElementById('embTip');

    function buildSeries() {
      const is9y = (span === '9y' && has9y);
      series = [];
      r.strategies.forEach(s => {
        const pts = is9y ? s.bt_nav_points : s.nav_points;
        const ret = is9y ? s.bt_return_pct : s.ytd_return_pct;
        if (pts && pts.length > 1) {
          series.push({
            id: s.id,
            label: s.id,
            color: RACE_COLORS[s.id] || '#475569',
            dashed: s.id === 'A_CSI300_ANCHOR',
            width: s.id === 'A_DIVIDEND_DEF' ? 3.0 : (s.id === 'A20_STK_ALLWEATHER_55' || s.id === 'A19_GLB6_M2_APEX' ? 2.2 : 1.7),
            ret: ret,
            pts: pts,
          });
        }
      });
      const bObj = is9y ? (r.bt_benchmark || bench) : bench;
      if (bObj && bObj.nav_points && bObj.nav_points.length > 1) {
        series.push({ id: 'CSI300', label: '510300 沪深300ETF', color: RACE_COLORS.CSI300, dashed: true, width: 2.0, ret: bObj.ytd_return_pct, pts: bObj.nav_points });
      }
      const m2Obj = r.bt_m2_benchmark;
      if (is9y && m2Obj && m2Obj.nav_points && m2Obj.nav_points.length > 1) {
        series.push({ id: 'CN_M2', label: '中国M2广义货币(印钞基准)', color: '#d97706', dashed: true, width: 2.3, ret: m2Obj.return_pct, pts: m2Obj.nav_points });
      }
      allDates = [...new Set(series.flatMap(s => s.pts.map(p => p.date)))].sort();
      series.forEach(s => {
        const m = new Map(s.pts.map(p => [p.date, Number(p.nav)]));
        let last = BASE;
        s.vals = allDates.map(d => { if (m.has(d) && isFinite(m.get(d))) last = m.get(d); return last; });
      });
      const avail = new Set(series.map(s => s.id));
      vis = new Set([...vis].filter(id => avail.has(id)));
      if (!vis.size) vis = new Set(series.filter(s => coreSet.has(s.id)).map(s => s.id));
    }

    function drawPills() {
      pillsEl.innerHTML = series.map(s => `<button type="button" class="emb-pill ${vis.has(s.id) ? 'on' : ''}" data-id="${s.id}"><span style="width:8px;height:8px;border-radius:50%;background:${s.color}"></span>${esc(s.label)} <span style="color:#64748b">${pct(s.ret, 1, 1)}</span></button>`).join('');
      pillsEl.querySelectorAll('.emb-pill').forEach(b => {
        b.onclick = () => {
          const id = b.dataset.id;
          if (vis.has(id) && vis.size > 1) vis.delete(id); else vis.add(id);
          drawPills(); drawChart();
        };
      });
    }

    let tvChart = null;
    const tvBox = document.getElementById('embTvContainer');

    function drawChart() {
      const act = series.filter(s => vis.has(s.id));
      if (!act.length || !allDates.length) return;
      const toY = nav => mode === 'pct' ? Number(((nav / BASE - 1) * 100).toFixed(2)) : Math.round(nav);

      // Prefer TradingView Lightweight Charts (interactive mouse-wheel zoom + drag pan + crosshair)
      if (tvBox && window.LightweightCharts && typeof window.LightweightCharts.createChart === 'function') {
        svg.style.display = 'none';
        tvBox.style.display = 'block';
        if (tvChart) { try { tvChart.remove(); } catch (_) {} tvChart = null; }
        tvBox.innerHTML = '';
        const w = Math.max(320, tvBox.clientWidth || stage.clientWidth || 920);
        tvChart = window.LightweightCharts.createChart(tvBox, {
          width: w, height: 330,
          layout: { background: { color: '#ffffff' }, textColor: '#475569', fontSize: 11 },
          grid: { vertLines: { color: '#f1f5f9' }, horzLines: { color: '#f1f5f9' } },
          rightPriceScale: { borderColor: '#e2e8f0' },
          timeScale: { borderColor: '#e2e8f0', timeVisible: false },
          crosshair: { mode: 0 },
        });
        const lineMeta = [];
        act.forEach(s => {
          const ls = tvChart.addLineSeries({
            color: s.color,
            lineWidth: s.width >= 2.8 ? 3 : 2,
            lineStyle: s.dashed ? 2 : 0,
            priceFormat: mode === 'pct'
              ? { type: 'custom', formatter: v => (v >= 0 ? '+' : '') + Number(v).toFixed(1) + '%' }
              : { type: 'custom', formatter: v => '¥' + (Number(v) / 10000).toFixed(1) + '万' },
            lastValueVisible: true,
            priceLineVisible: false,
          });
          const pts = allDates.map((d, i) => ({ time: d, value: toY(s.vals[i]) }));
          ls.setData(pts);
          lineMeta.push({ series: ls, s });
        });
        tvChart.timeScale().fitContent();
        tvChart.subscribeCrosshairMove(param => {
          if (!param || !param.time || !param.point || param.point.x < 0 || param.point.y < 0) {
            tip.style.display = 'none'; return;
          }
          const items = lineMeta.map(({ series: ls, s }) => {
            const val = param.seriesData ? param.seriesData.get(ls) : null;
            if (!val || val.value === undefined) return null;
            const v = Number(val.value);
            const pVal = mode === 'pct' ? v : ((v / BASE - 1) * 100);
            const navVal = mode === 'pct' ? BASE * (1 + v / 100) : v;
            return { label: s.label, color: s.color, p: pVal, nav: navVal };
          }).filter(Boolean).sort((a, b) => b.p - a.p);
          if (!items.length) { tip.style.display = 'none'; return; }
          tip.innerHTML = `<div style="font-weight:700;color:#cbd5e1;margin-bottom:4px;border-bottom:1px solid rgba(255,255,255,.12);padding-bottom:3px">${esc(String(param.time))} · 可滚轮缩放/拖拽</div>`
            + items.map(it => `<div style="display:flex;justify-content:space-between;gap:12px"><span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${it.color};margin-right:6px"></span>${esc(it.label)}</span><span>${it.p >= 0 ? '+' : ''}${it.p.toFixed(1)}% (¥${(it.nav / 10000).toFixed(1)}万)</span></div>`).join('');
          tip.style.display = 'block';
          const lx = param.point.x;
          tip.style.left = (lx > w * 0.56 ? Math.max(8, lx - tip.offsetWidth - 14) : Math.min(w - tip.offsetWidth - 8, lx + 14)) + 'px';
          tip.style.top = '12px';
        });
        return;
      }

      // Graceful SVG fallback when offline / CDN blocked
      if (tvBox) tvBox.style.display = 'none';
      svg.style.display = 'block';
      const W = 960, H = 310, pl = 62, pr = 18, pt = 14, pb = 28, pw = W - pl - pr, ph = H - pt - pb;
      let mn = Infinity, mx = -Infinity;
      act.forEach(s => s.vals.forEach(v => { const y = toY(v); if (y < mn) mn = y; if (y > mx) mx = y; }));
      const pad = Math.max((mx - mn) * 0.12, mode === 'pct' ? 1.2 : 5000);
      mn -= pad; mx += pad;
      const xOf = i => pl + (allDates.length > 1 ? (i / (allDates.length - 1)) * pw : 0);
      const yOf = v => pt + ph - ((v - mn) / (mx - mn)) * ph;
      let g = '';
      for (let k = 0; k <= 5; k++) {
        const v = mn + (mx - mn) * (k / 5), y = yOf(v);
        g += `<line x1="${pl}" y1="${y.toFixed(1)}" x2="${W - pr}" y2="${y.toFixed(1)}" stroke="#eef1f6"/>`;
        g += `<text x="${pl - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#64748b" font-size="11">${mode === 'pct' ? ((v >= 0 ? '+' : '') + v.toFixed(1) + '%') : ('¥' + (v / 10000).toFixed(1) + '万')}</text>`;
      }
      const bv = mode === 'pct' ? 0 : BASE;
      if (bv >= mn && bv <= mx) {
        const by = yOf(bv);
        g += `<line x1="${pl}" y1="${by.toFixed(1)}" x2="${W - pr}" y2="${by.toFixed(1)}" stroke="#cbd5e1" stroke-dasharray="4 4"/>`;
      }
      const step = Math.max(1, Math.floor(allDates.length / 6));
      for (let i = 0; i < allDates.length; i += step) {
        g += `<text x="${xOf(i).toFixed(1)}" y="${H - 7}" text-anchor="middle" fill="#64748b" font-size="11">${span === '9y' ? allDates[i].slice(0, 7) : allDates[i].slice(5)}</text>`;
      }
      act.forEach(s => {
        const dPath = s.vals.map((v, i) => `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(toY(v)).toFixed(1)}`).join(' ');
        g += `<path d="${dPath}" fill="none" stroke="${s.color}" stroke-width="${s.width}" ${s.dashed ? 'stroke-dasharray="6 4"' : ''} stroke-linejoin="round" stroke-linecap="round"/>`;
        g += `<circle cx="${xOf(allDates.length - 1).toFixed(1)}" cy="${yOf(toY(s.vals[s.vals.length - 1])).toFixed(1)}" r="3.5" fill="${s.color}"/>`;
      });
      g += `<line id="embRule" x1="0" y1="${pt}" x2="0" y2="${H - pb}" stroke="#94a3b8" stroke-dasharray="3 3" style="display:none"/>`;
      svg.innerHTML = g;
      geom = { W, pl, pw, act, xOf };
    }

    stage.onmousemove = e => {
      if (!geom || !allDates.length) return;
      const rect = stage.getBoundingClientRect();
      const rx = (e.clientX - rect.left) / rect.width * geom.W;
      const idx = Math.round(Math.max(0, Math.min(1, (rx - geom.pl) / geom.pw)) * (allDates.length - 1));
      const rule = document.getElementById('embRule');
      if (rule) { rule.setAttribute('x1', geom.xOf(idx).toFixed(1)); rule.setAttribute('x2', geom.xOf(idx).toFixed(1)); rule.style.display = 'block'; }
      const items = geom.act.map(s => ({ label: s.label, color: s.color, nav: s.vals[idx], p: (s.vals[idx] / BASE - 1) * 100 })).sort((a, b) => b.p - a.p);
      tip.innerHTML = `<div style="font-weight:700;color:#cbd5e1;margin-bottom:4px;border-bottom:1px solid rgba(255,255,255,.12);padding-bottom:3px">${allDates[idx]}</div>`
        + items.map(it => `<div style="display:flex;justify-content:space-between;gap:12px"><span><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${it.color};margin-right:6px"></span>${esc(it.label)}</span><span>${it.p >= 0 ? '+' : ''}${it.p.toFixed(1)}% (¥${(it.nav / 10000).toFixed(1)}万)</span></div>`).join('');
      tip.style.display = 'block';
      const lx = e.clientX - rect.left;
      tip.style.left = (lx > rect.width * 0.58 ? Math.max(8, lx - tip.offsetWidth - 14) : Math.min(rect.width - tip.offsetWidth - 8, lx + 14)) + 'px';
      tip.style.top = '12px';
    };
    stage.onmouseleave = () => { tip.style.display = 'none'; const rEl = document.getElementById('embRule'); if (rEl) rEl.style.display = 'none'; };
    const b9y = document.getElementById('embSpan9y'), bYtd = document.getElementById('embSpanYtd');
    if (b9y && bYtd) {
      b9y.classList.toggle('on', span === '9y'); bYtd.classList.toggle('on', span === 'ytd');
      b9y.onclick = () => { span = '9y'; b9y.classList.add('on'); bYtd.classList.remove('on'); buildSeries(); drawPills(); drawChart(); };
      bYtd.onclick = () => { span = 'ytd'; bYtd.classList.add('on'); b9y.classList.remove('on'); buildSeries(); drawPills(); drawChart(); };
    }
    document.getElementById('embModePct').onclick = () => { mode = 'pct'; document.getElementById('embModePct').classList.add('on'); document.getElementById('embModeNav').classList.remove('on'); drawChart(); };
    document.getElementById('embModeNav').onclick = () => { mode = 'nav'; document.getElementById('embModeNav').classList.add('on'); document.getElementById('embModePct').classList.remove('on'); drawChart(); };
    document.getElementById('embCore').onclick = () => { vis = new Set(series.filter(s => coreSet.has(s.id)).map(s => s.id)); drawPills(); drawChart(); };
    document.getElementById('embAll').onclick = () => { vis = new Set(series.map(s => s.id)); drawPills(); drawChart(); };
    window.addEventListener('resize', () => {
      if (tvChart && tvBox && tvBox.clientWidth > 100) {
        try { tvChart.applyOptions({ width: tvBox.clientWidth }); tvChart.timeScale().fitContent(); } catch (_) {}
      }
    });
    buildSeries(); drawPills(); drawChart();
  });

  // -------------------- 5. China Macro, Sector ETFs & Sentiment (Tab 3) --------------------
  Promise.all([
    fetchJson('./dashboard/data/macro_cn.json'),
    fetchJson('./dashboard/data/policy_signal.json'),
    fetchJson('./dashboard/data/market_ai_commentary.json'),
  ]).then(([mc, pol, aiMc]) => {
    if (!mc) return;
    const pulseEl = document.getElementById('macroPulseStrip');
    if (pulseEl && mc.pulse && mc.pulse.length) {
      pulseEl.innerHTML = mc.pulse.map(p =>
        `<div class="pulse-card"><div class="pc-k"><span>${esc(p.label)}</span><span>${esc(p.ticker.split('.')[0])}</span></div><div class="pc-v">${Number(p.value).toFixed(3)}</div><div class="pc-c ${chgCls(p.change_pct)}">${pct(p.change_pct)} <span style="font-size:10.5px;color:#64748b;font-weight:500">20日 ${pct(p.ret_20d_pct)}</span></div></div>`
      ).join('');
    }

    const s = mc.sentiment || {};
    const sentEl = document.getElementById('sentimentBody');
    if (sentEl) {
      const sc = Number(s.composite_score ?? 50);
      sentEl.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px">
        <div class="m-card"><div class="mk"><span>综合情绪温度</span><span>${esc(s.rating_zh || '中性')}</span></div><div class="mv" style="color:${sc >= 65 ? '#dc2626' : (sc <= 35 ? '#16a34a' : '#2563eb')}">${sc.toFixed(1)} / 100</div><div class="ms">广度 + 量能 + 政策脉冲加权</div></div>
        <div class="m-card"><div class="mk"><span>全A内部广度</span><span>MA50 上方占比</span></div><div class="mv">${s.breadth50_pct !== null && s.breadth50_pct !== undefined ? s.breadth50_pct + '%' : '—'}</div><div class="ms">低于 35% 为冰点/顶背离警戒</div></div>
        <div class="m-card"><div class="mk"><span>成交量能热度</span><span>5日/60日均额</span></div><div class="mv">${s.turnover_ratio !== null && s.turnover_ratio !== undefined ? s.turnover_ratio + 'x' : '—'}</div><div class="ms">1.0x 为常态；&gt;1.5x 偏热</div></div>
        <div class="m-card"><div class="mk"><span>政策面脉冲</span><span>${esc(s.policy_stance_zh || '政策中性')}</span></div><div class="mv">${s.policy_pulse_score !== null && s.policy_pulse_score !== undefined ? s.policy_pulse_score + ' / 100' : '—'}</div><div class="ms">权威部委与政策电报实时计分</div></div>
      </div>`;
    }

    const aiBox = document.getElementById('aiMacroBox');
    if (aiBox && (aiMc || s.ai_summary)) {
      const head = (aiMc && aiMc.headline) ? `<strong>🤖 AI 宏观与持仓诊断（${esc(aiMc.model || 'deepseek-flash')}）：${esc(aiMc.headline)}</strong><br>` : '<strong>🤖 AI 政策摘要：</strong>';
      const body = (aiMc && aiMc.summary) ? aiMc.summary : s.ai_summary;
      const pNote = (aiMc && aiMc.portfolio_note) ? `<div style="margin-top:6px;padding:7px 10px;border-radius:8px;background:#f8fbff;border-left:3px solid #2563eb;font-size:12.5px;color:#1e293b"><strong>📌 模拟盘仓位诊断：</strong>${esc(aiMc.portfolio_note)}</div>` : '';
      const wp = (aiMc && aiMc.watchpoints && aiMc.watchpoints.length) ? `<div style="margin-top:6px;font-size:12px;color:#475569">关注点：${aiMc.watchpoints.map(esc).join(' · ')}</div>` : '';
      aiBox.innerHTML = `<div class="ai-box">${head}${esc(body)}${pNote}${wp}</div>`;
    }

    // ERP Equity Risk Premium + Index PE/PB Historical Percentiles + Margin Balance
    const erpEl = document.getElementById('erpMarginBody');
    if (erpEl) {
      const ve = mc.valuation_erp || {};
      const erp = ve.erp;
      const mg = mc.margin_balance || {};
      let html = '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;margin-bottom:12px">';
      if (erp) {
        const erpCol = erp.erp_pct >= 5.0 ? '#dc2626' : (erp.erp_pct <= 3.0 ? '#16a34a' : '#2563eb');
        html += `<div class="m-card"><div class="mk"><span>沪深300 股债性价比 ERP</span><span>${esc(erp.zone_zh)}</span></div><div class="mv" style="color:${erpCol}">+${Number(erp.erp_pct).toFixed(2)}%</div><div class="ms">盈利收益率 ${erp.earnings_yield_pct}% (PE ${erp.csi300_pe}) - 中债10Y ${erp.cn10y_pct}%</div></div>`;
      }
      if (mg.rzrq_trillion) {
        html += `<div class="m-card"><div class="mk"><span>全A 两融总余额 (${esc(mg.date)})</span><span>${esc(mg.heat_zh)}</span></div><div class="mv">¥${Number(mg.rzrq_trillion).toFixed(2)}万亿</div><div class="ms">融资余额 ¥${Number(mg.rzye_trillion).toFixed(2)}万亿 · 近20日 ${mg.chg_20d_yi >= 0 ? '+' : ''}${mg.chg_20d_yi}亿</div></div>`;
      }
      html += '</div>';
      const idxs = ve.indices || [];
      if (idxs.length) {
        const rows = idxs.map(ix => {
          const zBg = ix.pe_pct <= 30 ? '#dcfce7;color:#166534' : (ix.pe_pct >= 75 ? '#fee2e2;color:#991b1b' : '#f1f5f9;color:#334155');
          return `<tr><td><strong>${esc(ix.name)}</strong> <span style="color:#64748b">${esc(ix.code)}</span></td><td style="text-align:right;font-weight:700">${ix.pe ?? '—'}</td><td style="text-align:right"><span style="padding:2px 7px;border-radius:999px;font-size:11px;font-weight:700;background:${zBg}">${ix.pe_pct !== null ? ix.pe_pct + '%' : '—'}</span></td><td style="text-align:right">${ix.pb ?? '—'} <span style="color:#64748b">(${ix.pb_pct !== null ? ix.pb_pct + '%' : '—'})</span></td><td style="text-align:right">${ix.roe_pct !== null ? ix.roe_pct + '%' : '—'}</td><td style="text-align:right;font-weight:700;color:#dc2626">${ix.div_yield_pct !== null ? ix.div_yield_pct + '%' : '—'}</td><td>${esc(ix.zone)}</td></tr>`;
        }).join('');
        html += tblShell('主要宽基与红利指数十年估值温度计', '蛋卷/中证官方口径 · PE 历史分位越低安全边际越高', ['指数', 'PE-TTM', 'PE 历史分位', 'PB (分位)', 'ROE', '股息率', '估值区间'], rows);
      }
      erpEl.innerHTML = html || '<div style="color:#64748b">暂无估值与两融数据。</div>';
    }

    // Zero-Hardcoded Evergreen Super-Theme Radar
    fetchJson('./dashboard/data/evergreen_themes_cn.json').then(er => {
      const el = document.getElementById('evergreenRadarBody');
      if (!el || !er || !(er.super_themes || []).length) return;
      txt('evergreenRadarSub', `${er.methodology || ''} · 截至 ${er.asof_date || '—'}`);
      const mkCards = (arr, isHot) => arr.map((x, i) => {
        const bg = isHot ? 'linear-gradient(135deg,#fff5f5,#fff)' : 'linear-gradient(135deg,#f0fdf4,#fff)';
        const bd = isHot ? '#fca5a5' : '#86efac';
        const col = isHot ? '#dc2626' : '#15803d';
        return `<div class="sec-tile" style="background:${bg};border-color:${bd}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:4px">
            <strong style="font-size:13.5px;color:${col}">${isHot ? '🔥 #' + (i + 1) : '❄️'} ${esc(x.name)}</strong>
            <span class="pill ${isHot ? 'policy-s' : 'bear'}" style="font-size:10.5px">${Number(x.radar_score).toFixed(1)}分</span>
          </div>
          <div style="font-size:11px;color:#64748b;margin:3px 0">动量${x.momentum_score} · 资金${x.liquidity_score} · 广度${x.breadth_score}${x.has_limit_up_leader ? ' · 🔥涨停龙头' : ''}</div>
          <div style="font-size:11.5px;display:flex;justify-content:space-between">
            <span>1D <b class="${chgCls(x.chg_1d)}">${pct(x.chg_1d)}</b> · 5D <b class="${chgCls(x.chg_5d)}">${pct(x.chg_5d)}</b></span>
            <span>主力 <b class="${chgCls(x.main_flow_yi)}">${x.main_flow_yi !== null && x.main_flow_yi !== undefined ? (Number(x.main_flow_yi) >= 0 ? '+' : '') + Number(x.main_flow_yi).toFixed(1) + '亿' : '—'}</b></span>
          </div>
          <div style="font-size:11px;color:#475569;margin-top:2px">领涨：${esc(x.leader_name || '—')} <span class="${chgCls(x.leader_chg)}">${pct(x.leader_chg)}</span></div>
        </div>`;
      }).join('');
      el.innerHTML = `<div style="font-size:12px;font-weight:700;color:#dc2626;margin-bottom:6px">🔥 今日 Top 5 超级主线（零关键词硬编码 · 纯资金+动量+广度共振）</div>
        <div class="sec-grid" style="margin-bottom:10px">${mkCards(er.super_themes || [], true)}</div>
        <div style="font-size:12px;font-weight:700;color:#15803d;margin-bottom:6px">❄️ 退潮 / 冷门警示区（Bottom 5）</div>
        <div class="sec-grid">${mkCards(er.cooling_themes || [], false)}</div>`;
    });

    // All 31 Shenwan L1 Industry Sectors Strength Heatmap & Sortable Leaderboard
    const allSecObj = mc.all_sectors || {};
    const allSecs = allSecObj.sectors || [];
    if (allSecs.length) {
      const bench = allSecObj.benchmark || {};
      const updStr = (allSecObj.updated_at || '').replace('T', ' ').slice(5, 16);
      txt('allSectorsSub', `${allSecObj.source || '申万一级全行业'} (${allSecs.length} 板块) · ${allSecObj.up_sectors || 0} 涨 / ${allSecObj.down_sectors || 0} 跌 · 沪深300 1D ${pct(bench.chg_1d)} / YTD ${pct(bench.chg_ytd)} · 更新 ${updStr}`);

      // Tab 1 Home Quick Strip
      const homeStrip = document.getElementById('homeSectorStrip');
      if (homeStrip) {
        const top3 = (allSecObj.top_1d || []).map(x => `<strong class="up">${esc(x.name)} ${pct(x.chg_1d)}</strong>`).join(' · ');
        const bot3 = (allSecObj.bottom_1d || []).map(x => `<strong class="down">${esc(x.name)} ${pct(x.chg_1d)}</strong>`).join(' · ');
        homeStrip.innerHTML = `<div class="sw-home-strip">
          <div style="display:flex;gap:12px;flex-wrap:wrap;align-items:center">
            <span>🔥 <strong>申万全行业强弱 (${allSecObj.up_sectors || 0}涨/${allSecObj.down_sectors || 0}跌)</strong></span>
            <span>领涨：${top3 || '—'}</span>
            <span>领跌：${bot3 || '—'}</span>
          </div>
          <button type="button" class="sw-jump-btn" id="jumpToAllSectors">查看全部 31 行业热力图 →</button>
        </div>`;
        const jBtn = document.getElementById('jumpToAllSectors');
        if (jBtn) {
          jBtn.addEventListener('click', () => {
            const tabBtn = document.querySelector('#tabbar button[data-tab="macro"]');
            if (tabBtn) tabBtn.click();
            setTimeout(() => {
              const card = document.getElementById('allSectorsCard');
              if (card) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }, 60);
          });
        }
      }

      let curMetric = 'chg_1d';
      let curGroup = 'ALL';
      let curView = 'both';
      const metricMeta = {
        chg_1d: { label: '今日 1D', fmt: v => pct(v), scale: 2.5 },
        chg_5d: { label: '近 5 日', fmt: v => pct(v), scale: 4.5 },
        chg_10d: { label: '近 10 日', fmt: v => pct(v), scale: 6.0 },
        chg_60d: { label: '近 60 日', fmt: v => pct(v), scale: 16.0 },
        chg_ytd: { label: '今年 YTD', fmt: v => pct(v), scale: 20.0 },
        main_flow_yi: { label: '主力净流入', fmt: v => (v === null || v === undefined || !isFinite(Number(v))) ? '—' : ((Number(v) >= 0 ? '+' : '') + Number(v).toFixed(1) + '亿'), scale: 25.0 },
        strength_score: { label: '综合强弱分', fmt: v => (v === null || v === undefined || !isFinite(Number(v))) ? '—' : Number(v).toFixed(1) + '分', scale: 50.0 },
      };

      const cellStyle = (val, mKey) => {
        if (val === null || val === undefined || !isFinite(Number(val))) return { cls: 'sw-neu', st: '' };
        const nv = Number(val);
        if (mKey === 'strength_score') {
          if (nv >= 75) return { cls: '', st: 'background:#dc2626;color:#fff;border-color:#b91c1c' };
          if (nv >= 60) return { cls: '', st: 'background:#fee2e2;color:#991b1b;border-color:#fca5a5' };
          if (nv <= 25) return { cls: '', st: 'background:#15803d;color:#fff;border-color:#166534' };
          if (nv <= 40) return { cls: '', st: 'background:#dcfce7;color:#166534;border-color:#86efac' };
          return { cls: 'sw-neu', st: '' };
        }
        const sc = (metricMeta[mKey] || {}).scale || 3.0;
        const ratio = Math.min(1, Math.abs(nv) / sc);
        if (nv > 0) {
          if (ratio >= 0.72) return { cls: '', st: 'background:#dc2626;color:#fff;border-color:#b91c1c' };
          if (ratio >= 0.35) return { cls: '', st: 'background:#fecaca;color:#991b1b;border-color:#f87171' };
          return { cls: '', st: 'background:#fef2f2;color:#b91c1c;border-color:#fecaca' };
        }
        if (nv < 0) {
          if (ratio >= 0.72) return { cls: '', st: 'background:#15803d;color:#fff;border-color:#166534' };
          if (ratio >= 0.35) return { cls: '', st: 'background:#bbf7d0;color:#166534;border-color:#4ade80' };
          return { cls: '', st: 'background:#f0fdf4;color:#15803d;border-color:#bbf7d0' };
        }
        return { cls: 'sw-neu', st: '' };
      };

      function renderAllSectors() {
        const meta = metricMeta[curMetric] || metricMeta.chg_1d;
        const filtered = (curGroup === 'ALL' ? allSecs : allSecs.filter(s => s.group === curGroup)).slice();
        filtered.sort((a, b) => {
          const av = a[curMetric], bv = b[curMetric];
          const na = (av === null || av === undefined) ? -999999 : Number(av);
          const nb = (bv === null || bv === undefined) ? -999999 : Number(bv);
          return nb - na;
        });

        // KPI Summary Strip
        const kpiEl = document.getElementById('allSectorsKpis');
        if (kpiEl) {
          const t3 = filtered.slice(0, 3);
          const b3 = filtered.slice(-3).reverse();
          const upCnt = filtered.filter(x => Number(x[curMetric] ?? 0) > (curMetric === 'strength_score' ? 50 : 0)).length;
          const dnCnt = filtered.length - upCnt;
          const upPct = filtered.length ? (upCnt / filtered.length * 100) : 50;
          const topFlow = allSecs.filter(x => x.main_flow_yi !== null && x.main_flow_yi !== undefined).slice().sort((a, b) => Number(b.main_flow_yi) - Number(a.main_flow_yi)).slice(0, 3);
          kpiEl.innerHTML = [
            `<div class="sw-kpi"><div class="sk-lbl">🏆 ${esc(meta.label)} · 最强 Top 3</div><div class="sk-val">${t3.map(x => `<span class="up">${esc(x.name)} ${esc(meta.fmt(x[curMetric]))}</span>`).join(' · ') || '—'}</div></div>`,
            `<div class="sw-kpi"><div class="sk-lbl">❄️ ${esc(meta.label)} · 最弱 Bottom 3</div><div class="sk-val">${b3.map(x => `<span class="down">${esc(x.name)} ${esc(meta.fmt(x[curMetric]))}</span>`).join(' · ') || '—'}</div></div>`,
            `<div class="sw-kpi"><div class="sk-lbl">📊 当前筛选强弱分布 (${filtered.length} 行业)</div><div class="sk-val"><span class="up">${upCnt} 偏强</span> / <span class="down">${dnCnt} 偏弱</span><div style="display:flex;height:6px;border-radius:999px;overflow:hidden;background:#e2e8f0;margin-top:5px"><div style="width:${upPct.toFixed(1)}%;background:#dc2626"></div><div style="width:${(100 - upPct).toFixed(1)}%;background:#16a34a"></div></div></div></div>`,
            `<div class="sw-kpi"><div class="sk-lbl">💰 今日主力净流入 Top 3</div><div class="sk-val">${topFlow.map(x => `<span class="${chgCls(x.main_flow_yi)}">${esc(x.name)} ${Number(x.main_flow_yi) >= 0 ? '+' : ''}${Number(x.main_flow_yi).toFixed(1)}亿</span>`).join(' · ') || '—'}</div></div>`,
          ].join('');
        }

        // Heatmap
        const hEl = document.getElementById('allSectorsHeatmap');
        if (hEl) {
          hEl.style.display = (curView === 'table') ? 'none' : 'grid';
          if (curView !== 'table') {
            hEl.innerHTML = filtered.map(s => {
              const v = s[curMetric];
              const subL = curMetric === 'chg_1d'
                ? `5日 ${pct(s.chg_5d)}`
                : `1D ${pct(s.chg_1d)}`;
              const subR = s.leader_name ? `${s.leader_name}` : (s.breadth_pct !== null && s.breadth_pct !== undefined ? `涨率${s.breadth_pct}%` : '');
              const tip = `${s.name} (${s.group}) | 1D: ${pct(s.chg_1d)} | 5D: ${pct(s.chg_5d)} | 10D: ${pct(s.chg_10d)} | 60D: ${pct(s.chg_60d)} | YTD: ${pct(s.chg_ytd)} | 强弱分: ${s.strength_score ?? '—'} | 主力: ${s.main_flow_yi !== null && s.main_flow_yi !== undefined ? (s.main_flow_yi >= 0 ? '+' : '') + s.main_flow_yi + '亿' : '—'} | 领涨: ${s.leader_name || '—'} ${pct(s.leader_chg)}`;
              const cs = cellStyle(v, curMetric);
              return `<div class="sw-cell ${cs.cls}" style="${cs.st}" title="${esc(tip)}">
                <div class="sc-top"><span class="sc-name">${esc(s.name)}</span><span class="sc-grp">${esc(s.group || '')}</span></div>
                <div class="sc-main">${esc(meta.fmt(v))}</div>
                <div class="sc-sub"><span>${esc(subL)}</span><span>${esc(subR)}</span></div>
              </div>`;
            }).join('');
          }
        }

        // Full Sortable Table
        const tEl = document.getElementById('allSectorsTableWrap');
        if (tEl) {
          tEl.style.display = (curView === 'heat') ? 'none' : 'block';
          if (curView !== 'heat') {
            const rows = filtered.map((s, idx) => {
              const sc = Number(s.strength_score ?? 50);
              const barCol = sc >= 70 ? '#dc2626' : (sc >= 55 ? '#ea580c' : (sc <= 30 ? '#16a34a' : '#64748b'));
              const tierCls = sc >= 75 ? 'policy-s' : (sc >= 55 ? 'bull' : (sc <= 30 ? 'bear' : 'neutral'));
              const flowStr = (s.main_flow_yi !== null && s.main_flow_yi !== undefined)
                ? `<span class="${chgCls(s.main_flow_yi)}" style="font-weight:700">${Number(s.main_flow_yi) >= 0 ? '+' : ''}${Number(s.main_flow_yi).toFixed(2)}</span>` : '—';
              const brStr = (s.up_count !== null && s.up_count !== undefined)
                ? `<span class="up">${s.up_count}</span>/<span class="down">${s.down_count}</span>` : '—';
              const ldStr = s.leader_name ? `${esc(s.leader_name)} <span class="${chgCls(s.leader_chg)}">${pct(s.leader_chg)}</span>` : '—';
              return `<tr>
                <td style="color:#64748b;font-weight:700">${idx + 1}</td>
                <td><strong>${esc(s.name)}</strong> <span style="color:#94a3b8;font-size:11px">${esc(s.code)}</span></td>
                <td><span class="pill neutral">${esc(s.group || '—')}</span></td>
                <td><div class="sw-bar"><strong style="color:${barCol}">${sc.toFixed(1)}</strong><div class="sw-bar-t"><div class="sw-bar-f" style="width:${Math.max(4, Math.min(100, sc)).toFixed(0)}%;background:${barCol}"></div></div><span class="pill ${tierCls}" style="font-size:10px;padding:1px 6px">${esc(s.strength_tier || '')}</span></div></td>
                <td style="text-align:right;font-weight:700" class="num ${chgCls(s.chg_1d)}">${pct(s.chg_1d)}</td>
                <td style="text-align:right;font-weight:650" class="num ${chgCls(s.chg_5d)}">${pct(s.chg_5d)}</td>
                <td style="text-align:right" class="num ${chgCls(s.chg_10d)}">${pct(s.chg_10d)}</td>
                <td style="text-align:right" class="num ${chgCls(s.chg_60d)}">${pct(s.chg_60d)}</td>
                <td style="text-align:right;font-weight:700" class="num ${chgCls(s.chg_ytd)}">${pct(s.chg_ytd)}</td>
                <td style="text-align:right" class="num ${chgCls(s.rs_ytd)}">${pct(s.rs_ytd)}</td>
                <td style="text-align:right" class="num">${flowStr}</td>
                <td style="text-align:right" class="num">${brStr}</td>
                <td style="text-align:right" class="num">${s.turnover_pct !== null && s.turnover_pct !== undefined ? Number(s.turnover_pct).toFixed(2) + '%' : '—'}</td>
                <td style="white-space:nowrap">${ldStr}</td>
              </tr>`;
            }).join('');
            tEl.innerHTML = tblShell(
              `申万全行业强弱全量排行 (${filtered.length} 个板块 · 按${meta.label}降序)`,
              '综合强弱分 = 1D(20%) + 5D(25%) + 10D(20%) + 60D(20%) + YTD(15%) 全市场横截面分位',
              ['#', '行业板块', '大类', '综合强弱 (0-100)', '今日 1D', '近 5 日', '近 10 日', '近 60 日', '今年 YTD', '相对300(YTD)', '主力净流(亿)', '涨/跌家数', '换手率', '领涨龙头'],
              rows
            );
          }
        }
      }

      document.querySelectorAll('#secMetricBar .flt-btn').forEach(b => b.addEventListener('click', () => {
        document.querySelectorAll('#secMetricBar .flt-btn').forEach(x => x.classList.remove('on'));
        b.classList.add('on');
        curMetric = b.dataset.m || 'chg_1d';
        renderAllSectors();
      }));
      document.querySelectorAll('#secGroupBar .flt-btn').forEach(b => b.addEventListener('click', () => {
        document.querySelectorAll('#secGroupBar .flt-btn').forEach(x => x.classList.remove('on'));
        b.classList.add('on');
        curGroup = b.dataset.g || 'ALL';
        renderAllSectors();
      }));
      document.querySelectorAll('#secViewBar .flt-btn').forEach(b => b.addEventListener('click', () => {
        document.querySelectorAll('#secViewBar .flt-btn').forEach(x => x.classList.remove('on'));
        b.classList.add('on');
        curView = b.dataset.v || 'both';
        renderAllSectors();
      }));
      renderAllSectors();
    } else {
      const hEl = document.getElementById('allSectorsHeatmap');
      if (hEl) hEl.innerHTML = '<div style="color:#64748b;font-size:12.5px">等待首次全行业强弱抓取（运行 <code>fetch_macro_cn.py</code> 或 <code>intraday-quotes.yml</code>）。</div>';
    }

    // 10 Policy Sector ETFs
    const secEl = document.getElementById('sectorEtfGrid');
    const tilts = (pol && pol.theme_tilts) || {};
    if (secEl && mc.sector_etfs) {
      secEl.innerHTML = mc.sector_etfs.map(e => {
        const pt = Number(tilts[e.theme] || 0);
        const pBadge = pt >= 0.15 ? `<span class="pill policy-s">政策+${(pt * 100).toFixed(0)}</span>` : (pt <= -0.15 ? `<span class="pill bull">承压${(pt * 100).toFixed(0)}</span>` : '<span class="pill neutral">政策中性</span>');
        return `<div class="sec-tile"><div style="display:flex;justify-content:space-between;align-items:center;gap:4px"><strong style="font-size:13px">${esc(e.theme)}</strong>${pBadge}</div><div style="font-size:11.5px;color:#64748b;margin:2px 0 4px">${esc(e.name)} (${esc(e.ticker.split('.')[0])})</div><div style="display:flex;justify-content:space-between;align-items:baseline"><span style="font-weight:800;font-size:14px" class="num ${chgCls(e.change_pct)}">${pct(e.change_pct)}</span><span style="font-size:11.5px;color:#64748b" class="num">20日 <b class="${chgCls(e.ret_20d_pct)}">${pct(e.ret_20d_pct)}</b></span></div></div>`;
      }).join('');
    }

    // China Macro Cards
    const mGrid = document.getElementById('chinaMacroGrid');
    if (mGrid && mc.china_macro && mc.china_macro.length) {
      mGrid.innerHTML = mc.china_macro.map(m => {
        const valStr = m.value !== null && m.value !== undefined ? `${m.value}${m.unit || ''}` : '—';
        const prevStr = m.prev !== null && m.prev !== undefined ? `前值 ${m.prev}${m.unit || ''}` : '';
        return `<div class="m-card"><div class="mk"><span>${esc(m.name)}</span><span>${esc(m.period || '')}</span></div><div class="mv">${esc(valStr)}</div><div class="ms">${esc(prevStr)}${prevStr ? ' · ' : ''}${esc(m.note || '')}</div></div>`;
      }).join('');
    } else if (mGrid) {
      mGrid.innerHTML = '<div style="color:#64748b;font-size:12.5px">等待首次宏观指标抓取（触发 <code>policy-macro.yml</code>）。</div>';
    }

    // Read-only M2 vs M1 SVG Chart
    const liqEl = document.getElementById('liquidityCharts');
    const ms = mc.m2_m1_series || [];
    if (liqEl && ms.length > 2) {
      const W = 820, H = 160, pl = 44, pr = 16, pt = 14, pb = 24, pw = W - pl - pr, ph = H - pt - pb;
      const allV = ms.flatMap(x => [x.m2, x.m1]).filter(v => v !== null && isFinite(v));
      let mn = Math.min(...allV, 0) - 1, mx = Math.max(...allV, 10) + 1;
      const xOf = i => pl + (i / (ms.length - 1)) * pw;
      const yOf = v => pt + ph - ((v - mn) / (mx - mn)) * ph;
      const pM2 = ms.map((x, i) => `${i === 0 ? 'M' : 'L'}${xOf(i).toFixed(1)},${yOf(x.m2).toFixed(1)}`).join(' ');
      const pM1 = ms.filter(x => x.m1 !== null).map((x, i) => `${i === 0 ? 'M' : 'L'}${xOf(ms.indexOf(x)).toFixed(1)},${yOf(x.m1).toFixed(1)}`).join(' ');
      liqEl.innerHTML = `<div class="mom-box"><div class="mom-box-h"><strong>📈 中国货币流动性剪刀差走势（M2 同比 vs M1 同比 · 只读宏观展示）</strong><span style="font-size:12px"><span style="color:#2563eb;font-weight:700">● M2</span> · <span style="color:#dc2626;font-weight:700">● M1</span></span></div>
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:150px;display:block">
          <line x1="${pl}" y1="${yOf(0).toFixed(1)}" x2="${W - pr}" y2="${yOf(0).toFixed(1)}" stroke="#cbd5e1" stroke-dasharray="4 3"/>
          <path d="${pM2}" fill="none" stroke="#2563eb" stroke-width="2.2"/><path d="${pM1}" fill="none" stroke="#dc2626" stroke-width="2.2"/>
          <text x="${pl}" y="${H - 5}" font-size="10.5" fill="#64748b">${esc(ms[0].period)}</text>
          <text x="${W - pr}" y="${H - 5}" text-anchor="end" font-size="10.5" fill="#64748b">${esc(ms[ms.length - 1].period)}</text>
        </svg></div>`;
    }

    // Global Markets
    const gEl = document.getElementById('globalMarketsGrid');
    if (gEl && mc.global_markets && mc.global_markets.length) {
      gEl.innerHTML = mc.global_markets.map(g =>
        `<div class="pulse-card"><div class="pc-k"><span>${esc(g.label)}</span><span>${esc(g.date || '')}</span></div><div class="pc-v">${Number(g.value).toLocaleString()}</div><div class="pc-c ${chgCls(g.change_pct)}">${pct(g.change_pct)}</div></div>`
      ).join('');
    }
  });

  // -------------------- 6. Policy & Financial News (Tab 4) --------------------
  fetchJson('./dashboard/data/policy_news.json').then(pn => {
    if (!pn) return;
    const sig = pn.policy_signal || {};
    txt('policySub', `更新于 ${fmtBjTime(pn.generated_at)} · 数据源：${(pn.sources || []).join(' / ') || '公开政策源'}`);

    const ban = document.getElementById('policyPulseBanner');
    if (ban) {
      const pp = Number(sig.policy_pulse_score ?? 50);
      const bullPills = (sig.top_bull_themes || []).map(x => `<span class="pill policy-s">🔥 ${esc(x.theme)} +${(x.score * 100).toFixed(0)}</span>`).join(' ');
      const bearPills = (sig.top_bear_themes || []).map(x => `<span class="pill bull">⚠️ ${esc(x.theme)} ${(x.score * 100).toFixed(0)}</span>`).join(' ');
      ban.innerHTML = `<div class="ai-box" style="margin-bottom:12px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
          <strong>🏛️ 今日政策温度计：${pp.toFixed(1)} / 100 · ${esc(sig.stance_zh || '政策中性')}</strong>
          <div style="display:flex;gap:5px;flex-wrap:wrap">${bullPills} ${bearPills}</div>
        </div>
        ${sig.ai_summary ? `<div style="font-size:13px">${esc(sig.ai_summary)} <span style="font-size:11px;color:#64748b">(${esc(sig.ai_model || 'deepseek-flash')})</span></div>` : '<div style="font-size:12px;color:#64748b">基于国务院/央行/证监会/财联社电报关键词权重自动评分；在 GitHub Secrets 配置 <code>DEEPSEEK_API_KEY</code> 后自动生成 DeepSeek V4.1 政策深度摘要。</div>'}
      </div>`;
    }

    const renderItem = it => {
      const lvl = it.policy_level || 'NEWS';
      const lvlCls = lvl === 'S' ? 'pol-s' : (lvl === 'A' ? 'pol-a' : (lvl === 'B' ? 'pol-b' : ''));
      const lvlPill = lvl === 'S' ? '<span class="pill policy-s">🔥 S级重磅</span>' : (lvl === 'A' ? '<span class="pill policy-a">A级部委</span>' : (lvl === 'B' ? '<span class="pill policy-b">B级行业政策</span>' : ''));
      const sPill = it.sentiment === 'bullish' ? '<span class="pill policy-s">🔴 偏利好</span>' : (it.sentiment === 'bearish' ? '<span class="pill bull">🟢 偏利空</span>' : '<span class="pill neutral">⚪ 中性</span>');
      const thPills = (it.themes || []).map(t => `<span class="pill neutral">${esc(t)}</span>`).join('');
      const auth = (it.authorities || []).join('·');
      return `<div class="news-row ${lvlCls}" data-lvl="${esc(lvl)}" data-sent="${esc(it.sentiment || 'neutral')}" data-auth="${esc(auth)}">
        <div class="nr-top">${lvlPill}${sPill}${thPills}<span style="color:#64748b;margin-left:auto">${esc(it.source || '')} · ${esc((it.published_at || '').replace('T', ' ').slice(5, 16))}</span></div>
        <a class="nr-title" href="${esc(it.url || '#')}" target="_blank" rel="noopener">${esc(it.headline)}</a>
        <div class="nr-meta"><span>${esc(it.rationale || '')}</span>${auth ? `<span>机构：${esc(auth)}</span>` : ''}</div>
      </div>`;
    };

    const pList = document.getElementById('policyList');
    const pItems = pn.policy_items || [];
    if (pList) pList.innerHTML = pItems.length ? pItems.map(renderItem).join('') : '<div style="color:#64748b">暂无最新政策条目。</div>';

    document.querySelectorAll('#policyFilterBar .flt-btn').forEach(btn => {
      btn.onclick = () => {
        document.querySelectorAll('#policyFilterBar .flt-btn').forEach(b => b.classList.remove('on'));
        btn.classList.add('on');
        const f = btn.dataset.f;
        pList.querySelectorAll('.news-row').forEach(row => {
          const show = f === 'all'
            || (f === 's' && row.dataset.lvl === 'S')
            || (f === 'core' && /国务院|央行|人民银行|证监会|财政部|政治局|发改委/.test(row.dataset.auth || ''))
            || (f === 'bull' && row.dataset.sent === 'bullish')
            || (f === 'bear' && row.dataset.sent === 'bearish');
          row.style.display = show ? '' : 'none';
        });
      };
    });

    const mList = document.getElementById('newsMarketList');
    const mItems = pn.market_news || [];
    if (mList) mList.innerHTML = mItems.length ? mItems.map(renderItem).join('') : '<div style="color:#64748b">暂无市场快讯。</div>';

    document.querySelectorAll('#newsFilterBar .flt-btn').forEach(btn => {
      btn.onclick = () => {
        document.querySelectorAll('#newsFilterBar .flt-btn').forEach(b => b.classList.remove('on'));
        btn.classList.add('on');
        const f = btn.dataset.f;
        mList.querySelectorAll('.news-row').forEach(row => {
          const show = f === 'all' || (f === 'bull' && row.dataset.sent === 'bullish') || (f === 'bear' && row.dataset.sent === 'bearish');
          row.style.display = show ? '' : 'none';
        });
      };
    });

    const tkWrap = document.getElementById('newsTickerWrap');
    const tkNews = pn.ticker_news || {};
    const tkKeys = Object.keys(tkNews);
    if (tkWrap && tkKeys.length) {
      tkWrap.innerHTML = '<h3 style="font-size:14px;margin-bottom:8px">📌 当前持仓个股联动新闻</h3>'
        + tkKeys.map(k => `<div style="margin-bottom:10px"><div style="font-weight:700;font-size:12.5px;color:#1e3a8a;margin-bottom:5px">${esc(k)}</div>${(tkNews[k] || []).map(renderItem).join('')}</div>`).join('');
    }
  });
})();
