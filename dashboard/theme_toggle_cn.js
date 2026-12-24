/* A-Share Terminal Day / Cyber-Dark Dual Mode Toggle (Zero white-box glitches, preserves Red-Up/Green-Down) */
(function () {
  'use strict';
  const KEY = 'cn_terminal_theme';
  const CSS = `
    html.cn-dark { color-scheme: dark; }
    html.cn-dark, html.cn-dark body { background:#0b1120 !important; color:#e2e8f0 !important; }
    /* Prevent gradient background-clip:text from turning emojis into solid white boxes in dark mode */
    html.cn-dark h1, html.cn-dark h2, html.cn-dark h3 {
      background: none !important;
      -webkit-background-clip: border-box !important;
      background-clip: border-box !important;
      -webkit-text-fill-color: currentColor !important;
      color: #f1f5f9 !important;
    }
    html.cn-dark .card, html.cn-dark .kpi, html.cn-dark .mom-kpi, html.cn-dark .mom-box,
    html.cn-dark .mom-risk-box, html.cn-dark .m-card, html.cn-dark .sec-tile,
    html.cn-dark .news-row, html.cn-dark .runtime-strip, html.cn-dark #tabbar,
    html.cn-dark .pulse-card, html.cn-dark .lab-chip, html.cn-dark .sw-kpi,
    html.cn-dark .hero, html.cn-dark .memo-box, html.cn-dark .halt-banner.ok,
    html.cn-dark .tbl-shell, html.cn-dark .tbl-h {
      background:#111827 !important; color:#e2e8f0 !important; border-color:#1f2937 !important;
    }
    /* Override inline light backgrounds inside dynamic JS-rendered cards in dark mode */
    html.cn-dark #momThermometerBox div,
    html.cn-dark #cnPaperCardWrap > div,
    html.cn-dark #cnPaperCardWrap div[style*="background:#fff"],
    html.cn-dark #cnPaperCardWrap div[style*="linear-gradient"],
    html.cn-dark #divShieldBanner > div,
    html.cn-dark #evergreenRadarCard .sec-tile,
    html.cn-dark #deepCommitteeBody > div > div,
    html.cn-dark #extVerdictOutput > div {
      background:#111827 !important; color:#e2e8f0 !important; border-color:#263245 !important;
    }
    html.cn-dark #momThermometerBox div[style*="background:#f8fafc"],
    html.cn-dark #momThermometerBox div[style*="background:#fef2f2"],
    html.cn-dark #cnPaperCardWrap span[style*="background:#fff"],
    html.cn-dark #cnPaperCardWrap span[style*="background:#f8fafc"] {
      background:#1e293b !important; color:#e2e8f0 !important; border-color:#334155 !important;
    }
    html.cn-dark #cnPaperCardWrap strong,
    html.cn-dark #momThermometerBox strong,
    html.cn-dark .tbl-h strong { color:#f8fafc !important; }
    html.cn-dark .bar-track, html.cn-dark .wbar-t, html.cn-dark .sw-bar-t {
      background:#1e293b !important;
    }
    /* Dark-mode readable badges, pills & curve legend chips */
    html.cn-dark .badge.ok, html.cn-dark .pill.ok, html.cn-dark .pill.bear {
      background:#064e3b !important; color:#a7f3d0 !important; border-color:#065f46 !important;
    }
    html.cn-dark .badge.danger, html.cn-dark .pill.bull, html.cn-dark .pill.policy-s {
      background:#7f1d1d !important; color:#fecaca !important; border-color:#991b1b !important;
    }
    html.cn-dark .badge.info, html.cn-dark .pill.etf, html.cn-dark .pill.policy-b {
      background:#1e3a8a !important; color:#bfdbfe !important; border-color:#1d4ed8 !important;
    }
    html.cn-dark .badge.warn, html.cn-dark .pill.warn {
      background:#78350f !important; color:#fde68a !important; border-color:#92400e !important;
    }
    html.cn-dark .badge.neutral, html.cn-dark .pill.neutral,
    html.cn-dark .emb-ctrl, html.cn-dark #curvePills button, html.cn-dark #embPills button,
    html.cn-dark #erpMarginBody span[style*="background:#f1f5f9"] {
      background:#1e293b !important; color:#cbd5e1 !important; border-color:#334155 !important;
    }
    html.cn-dark .emb-ctrl.on {
      background:#2563eb !important; color:#fff !important; border-color:#3b82f6 !important;
    }
    html.cn-dark .sw-cell[style*="background:#fef2f2"] {
      background:#451a1a !important; color:#fca5a5 !important; border-color:#7f1d1d !important;
    }
    html.cn-dark .sw-cell[style*="background:#f0fdf4"] {
      background:#0f2e1f !important; color:#86efac !important; border-color:#14532d !important;
    }
    html.cn-dark .k-val[style*="color:#0f172a"] { color:#f8fafc !important; }
    html.cn-dark table, html.cn-dark td { background:#111827 !important; color:#e2e8f0 !important; border-color:#1f2937 !important; }
    html.cn-dark th { background:#0f172a !important; color:#94a3b8 !important; border-color:#1f2937 !important; }
    html.cn-dark tr.row-hl td, html.cn-dark tr.active td { background:#1e293b !important; }
    html.cn-dark .muted, html.cn-dark .sec-sub, html.cn-dark .brand-sub, html.cn-dark .mk-sub,
    html.cn-dark .k-sub, html.cn-dark .k-lbl, html.cn-dark .mk-lbl { color:#94a3b8 !important; }
    html.cn-dark .btn, html.cn-dark .back, html.cn-dark .flt-btn, html.cn-dark .tag,
    html.cn-dark .code-pill, html.cn-dark .sw-jump-btn {
      background:#1e293b !important; color:#e2e8f0 !important; border-color:#334155 !important;
    }
    html.cn-dark .flt-btn.on, html.cn-dark #tabbar button.active {
      background:#2563eb !important; color:#fff !important; border-color:#3b82f6 !important;
    }
    html.cn-dark #tabbar button { color:#cbd5e1 !important; }
    html.cn-dark .sw-home-strip, html.cn-dark .ai-box, html.cn-dark .mom-banner,
    html.cn-dark #scrCountdownBar {
      background:#172033 !important; border-color:#334155 !important; color:#e2e8f0 !important;
    }
    .sw-cell.sw-neu { background:#f8fafc; color:#334155; border-color:#e2e8f0; }
    html.cn-dark .sw-cell.sw-neu { background:#1e293b !important; color:#e2e8f0 !important; border-color:#334155 !important; }
    html.cn-dark textarea, html.cn-dark input, html.cn-dark select {
      background:#0f172a !important; color:#e2e8f0 !important; border-color:#334155 !important;
    }
    html.cn-dark .up { color:#f87171 !important; }
    html.cn-dark .down { color:#4ade80 !important; }
    .cn-theme-fab {
      position:fixed; right:16px; bottom:16px; z-index:9990;
      display:inline-flex; align-items:center; gap:6px;
      padding:8px 14px; border-radius:999px; font-size:12px; font-weight:700;
      border:1px solid #cbd5e1; background:rgba(255,255,255,.94); color:#0f172a;
      box-shadow:0 6px 20px rgba(15,23,42,.14); cursor:pointer; backdrop-filter:blur(8px);
      transition:none; will-change:auto;
    }
    html.cn-dark .cn-theme-fab {
      background:rgba(15,23,42,.92); color:#f8fafc; border-color:#38bdf8;
      box-shadow:0 6px 22px rgba(56,189,248,.22);
    }
  `;
  const st = document.createElement('style');
  st.textContent = CSS;
  document.head.appendChild(st);

  function applyTheme(mode) {
    const isDark = mode === 'dark';
    document.documentElement.classList.toggle('cn-dark', isDark);
    const btn = document.getElementById('cnThemeToggleFab');
    if (btn) btn.textContent = isDark ? '☀️ 白天模式' : '🌙 赛博暗黑';
  }

  const saved = localStorage.getItem(KEY) || 'light';
  applyTheme(saved);

  window.addEventListener('DOMContentLoaded', () => {
    if (document.getElementById('cnThemeToggleFab')) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.id = 'cnThemeToggleFab';
    btn.className = 'cn-theme-fab';
    btn.textContent = document.documentElement.classList.contains('cn-dark') ? '☀️ 白天模式' : '🌙 赛博暗黑';
    btn.addEventListener('click', () => {
      const next = document.documentElement.classList.contains('cn-dark') ? 'light' : 'dark';
      localStorage.setItem(KEY, next);
      applyTheme(next);
    });
    document.body.appendChild(btn);
  });
})();
