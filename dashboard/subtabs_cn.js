/* Shared Zero-Duplication Sub-Tab Controller for Invest Terminal CN
 *
 * Declarative usage:
 *   <div class="cn-subtabs" data-st-group="myGroup">
 *     <button type="button" class="cn-stab on" data-st-target="panelA">Tab A</button>
 *     <button type="button" class="cn-stab" data-st-target="panelB">Tab B</button>
 *   </div>
 *   <div class="cn-spanel on" data-st-group="myGroup" id="panelA">...</div>
 *   <div class="cn-spanel" data-st-group="myGroup" id="panelB">...</div>
 */
(function () {
  'use strict';

  const CSS = `
    .cn-subtabs{display:flex;gap:7px;flex-wrap:wrap;align-items:center;margin:0 0 12px;padding:6px 8px;border-radius:12px;border:1px solid #e2e8f0;background:#ffffff;box-shadow:0 2px 6px rgba(15,23,42,.04)}
    .cn-stab{border:1px solid #cbd5e1;background:#f8fafc;color:#334155;border-radius:9px;padding:6px 13px;font-size:12.5px;font-weight:750;cursor:pointer;transition:all .14s}
    .cn-stab:hover:not(.on){border-color:#2563eb;color:#1d4ed8;background:#eff6ff}
    .cn-stab.on{background:linear-gradient(135deg,#2563eb,#1d4ed8);color:#fff;border-color:transparent;box-shadow:0 2px 8px rgba(37,99,235,.25)}
    .cn-spanel{display:none}
    .cn-spanel.on{display:block}
    html.cn-dark .cn-subtabs{background:#0f172a;border-color:#1e293b}
    html.cn-dark .cn-stab{background:#1e293b;color:#cbd5e1;border-color:#334155}
    html.cn-dark .cn-stab:hover:not(.on){border-color:#60a5fa;color:#93c5fd}
    html.cn-dark .cn-stab.on{background:linear-gradient(135deg,#2563eb,#7c3aed);color:#fff;border-color:transparent}
  `;
  const st = document.createElement('style');
  st.textContent = CSS;
  document.head.appendChild(st);

  document.addEventListener('click', (e) => {
    const btn = e.target && e.target.closest ? e.target.closest('.cn-stab[data-st-target]') : null;
    if (!btn) return;
    const bar = btn.closest('.cn-subtabs[data-st-group]');
    if (!bar) return;
    const grp = bar.dataset.stGroup;
    const targetId = btn.dataset.stTarget;
    bar.querySelectorAll('.cn-stab').forEach(b => b.classList.toggle('on', b === btn));
    document.querySelectorAll(`.cn-spanel[data-st-group="${grp}"]`).forEach(p => {
      p.classList.toggle('on', p.id === targetId);
    });
    // Trigger gentle resize so any SVG/chart inside newly revealed panel recalculates cleanly
    try { window.dispatchEvent(new Event('resize')); } catch (_) {}
  });
})();
