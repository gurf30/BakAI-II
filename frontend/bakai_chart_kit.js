/**
 * BakAI-II Shared Interactive Chart Kit:
 * - Cursor / touch crosshair + live multi-value tooltip on all SVG charts
 * - Enlarged zoom modal with wheel zoom, drag-to-zoom selection, +/- buttons & panning
 * - Shared Eating & Rumination (אכילה והעלאת גרה) chart & table section
 */
(function (global) {
  'use strict';

  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  const fmtNum = (n, d = 1) => (
    n === null || n === undefined || Number.isNaN(Number(n))
      ? '—'
      : Number(n).toLocaleString('he-IL', { maximumFractionDigits: d })
  );

  function fmtDateIl(iso) {
    const m = String(iso ?? '').match(/^(\d{4})-(\d{2})-(\d{2})/);
    return m ? `${m[3]}/${m[2]}/${m[1]}` : (iso ? String(iso) : '—');
  }

  function todayIl() {
    try {
      return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Jerusalem' }).format(new Date());
    } catch (_) {
      return new Date().toISOString().slice(0, 10);
    }
  }

  function nowHourIl() {
    try {
      const parts = new Intl.DateTimeFormat('sv-SE', {
        timeZone: 'Asia/Jerusalem', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', hour12: false,
      }).formatToParts(new Date());
      const g = (t) => (parts.find((p) => p.type === t) || {}).value || '00';
      const hh = g('hour') === '24' ? '00' : g('hour');
      return `${g('year')}-${g('month')}-${g('day')} ${hh}:00`;
    } catch (_) {
      return `${todayIl()} 12:00`;
    }
  }

  function addDaysIso(iso, delta) {
    const m = String(iso || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return String(iso || '');
    const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + delta));
    return dt.toISOString().slice(0, 10);
  }

  function addHoursTs(tsStr, deltaHours) {
    const m = String(tsStr || '').match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2})/);
    if (!m) return String(tsStr || '');
    const dt = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]) + deltaHours));
    return `${dt.toISOString().slice(0, 10)} ${dt.toISOString().slice(11, 13)}:00`;
  }

  function extendDailyRowsToToday(rows, dateField, makeGapRow, minSpanDays = 10) {
    const today = todayIl();
    const sorted = [...(rows || [])].sort((a, b) => String(a[dateField]).localeCompare(String(b[dateField])));
    if (!sorted.length) {
      const span = Math.max(2, Number(minSpanDays) || 10);
      const out = [];
      for (let i = span - 1; i >= 0; i--) {
        out.push(makeGapRow(addDaysIso(today, -i)));
      }
      return out;
    }
    const out = [...sorted];
    const lastD = String(out[out.length - 1][dateField] || '').slice(0, 10);
    if (lastD && lastD < today) {
      const minFillStart = addDaysIso(today, -400);
      let cursor = addDaysIso(lastD, 1);
      if (cursor < minFillStart) {
        cursor = minFillStart;
        const bridge = addDaysIso(today, -(Math.max(10, Number(minSpanDays) || 90) - 1));
        if (bridge > lastD && bridge > cursor) cursor = bridge;
      }
      let guard = 0;
      while (cursor <= today && guard < 420) {
        out.push(makeGapRow(cursor));
        cursor = addDaysIso(cursor, 1);
        guard++;
      }
    }
    return out;
  }

  const EVENT_LAYER_GROUPS = [
    { key: 'DIAG_TREAT', label: 'טיפולים/אבחנות', color: '#d97706', cats: ['DIAG_TREAT'] },
    { key: 'INSEM', label: 'הזרעות', color: '#1d4ed8', cats: ['INSEM', 'INSEMINATION'] },
    { key: 'PREG_CHECK', label: 'בדיקות הריון', color: '#2563EB', cats: ['PREG_CHECK'] },
    { key: 'CALVING', label: 'המלטה/ייבוש', color: '#b3261e', cats: ['CALVING', 'DRY_OFF', 'ABORTION'] },
    { key: 'VET_VISIT', label: 'ביקור רופא', color: '#1B365D', cats: ['VET_VISIT'] },
    { key: 'OTHER', label: 'נעה/מצוקה', color: '#7c3aed', cats: ['NOA_EVENT', 'AFIMILK_DISTRESS', 'EXIT'] },
  ];

  function createEventFilterState(extraOpts = {}) {
    const st = {};
    EVENT_LAYER_GROUPS.forEach((g) => { st[g.key] = true; });
    if (extraOpts.includeReviews) st.MILK_REVIEW = true;
    return st;
  }

  function eventGroupForCat(cat) {
    const c = String(cat || '').toUpperCase();
    for (const g of EVENT_LAYER_GROUPS) {
      if (g.cats.includes(c)) return g.key;
    }
    return 'OTHER';
  }

  function filterEventsByLayer(chartEvents, evFilterState) {
    if (!evFilterState) return chartEvents || [];
    return (chartEvents || []).filter((ev) => evFilterState[eventGroupForCat(ev.category)] !== false);
  }

  function renderEventCheckboxesHtml(evFilterState, chartEvents, extraOpts = {}) {
    const counts = {};
    (chartEvents || []).forEach((ev) => {
      const k = eventGroupForCat(ev.category);
      counts[k] = (counts[k] || 0) + 1;
    });
    const items = [...EVENT_LAYER_GROUPS];
    if (extraOpts.includeReviews) {
      items.push({ key: 'MILK_REVIEW', label: 'ביקורת חלב', color: '#2B4C7E', countOverride: extraOpts.reviewCount || 0 });
    }
    return `
      <div class="bck-ev-checks">
        <span style="font-size:11px;font-weight:800;color:#52627A;">אירועים בגרף:</span>
        ${items.map((g) => {
          const checked = !evFilterState || evFilterState[g.key] !== false;
          const cnt = g.countOverride != null ? g.countOverride : (counts[g.key] || 0);
          return `<label class="bck-ev-chk ${cnt === 0 ? 'empty' : ''}">
            <input type="checkbox" data-bck-evgrp="${esc(g.key)}" ${checked ? 'checked' : ''}>
            <span class="bck-ev-dot" style="background:${g.color};"></span>
            <span>${esc(g.label)}${cnt ? ` (${cnt})` : ''}</span>
          </label>`;
        }).join('')}
      </div>
    `;
  }

  function bindEventCheckboxHandlers(scope, evFilterState, onChangeFn) {
    if (!scope || !evFilterState) return;
    scope.querySelectorAll('[data-bck-evgrp]').forEach((inp) => {
      inp.addEventListener('change', () => {
        evFilterState[inp.getAttribute('data-bck-evgrp')] = inp.checked;
        if (typeof onChangeFn === 'function') onChangeFn();
      });
    });
  }

  function renderCowHeroHtml(c, opts = {}) {
    injectCssOnce();
    const cow = c || {};
    const tag = cow.farm_tag || '—';
    const grp = cow.current_group || 'ללא קבוצה';
    const breed = cow.breed_label || cow.breed || '—';
    const sire = cow.sire_name
      ? `${cow.sire_name}${cow.sire_id ? ` (#${cow.sire_id})` : ''}`
      : (cow.sire_id ? `#${cow.sire_id}` : '—');
    const damTag = cow.dam_farm_tag || '';
    const damText = cow.dam_name || (damTag ? `#${damTag}` : (cow.dam_gov_id || '—'));
    let damHtml = `<strong>${esc(damText)}</strong>`;
    if (damTag) {
      if (opts.damAction === 'openCowCard') {
        damHtml = `<button type="button" onclick="openCowCard('${esc(damTag)}')">${esc(damText)}</button>`;
      } else if (opts.farmId) {
        damHtml = `<a href="/app/cowcard/?farm=${encodeURIComponent(opts.farmId)}&cow=${encodeURIComponent(damTag)}">${esc(damText)}</a>`;
      }
    }
    return `
      <div class="bck-cow-hero">
        <span class="bck-cow-hero-num">פרה #${esc(tag)}</span>
        <span class="bck-cow-hero-grp">קבוצה: ${esc(grp)}</span>
        <div class="bck-cow-hero-meta">
          <span>גזע: <strong>${esc(breed)}</strong></span>
          <span>אב: <strong>${esc(sire)}</strong></span>
          <span>אם: ${damHtml}</span>
        </div>
      </div>
    `;
  }

  function buildEventPinsSvg(visEvents, xAtDate, padT, pH, pinAttr = 'data-bck-ev-idx', pillTopY = 3) {
    const groupsByDate = new Map();
    (visEvents || []).forEach((ev, idx) => {
      const dt = String(ev.date || '').slice(0, 10);
      if (!groupsByDate.has(dt)) groupsByDate.set(dt, []);
      groupsByDate.get(dt).push({ ev, idx });
    });
    const out = [];
    groupsByDate.forEach((arr) => {
      const n = arr.length;
      arr.forEach(({ ev, idx }, slot) => {
        const baseX = xAtDate(ev.date);
        const dx = n > 1 ? Math.max(-14, Math.min(14, (slot - (n - 1) / 2) * 13)) : 0;
        const ex = (baseX + dx).toFixed(1);
        const py = pillTopY + (n > 2 && slot % 2 === 1 ? 11 : 0);
        const col = ev.color || '#7c3aed';
        out.push(`<g style="cursor:pointer" ${pinAttr}="${idx}">
          <line x1="${baseX.toFixed(1)}" y1="${Math.max(py + 14, padT - 10)}" x2="${baseX.toFixed(1)}" y2="${padT + pH}" stroke="${col}" stroke-width="1" stroke-dasharray="3 2" opacity="0.48" style="pointer-events:none"/>
          <rect x="${Number(ex) - 7.5}" y="${py}" width="15" height="14" rx="7" fill="${col}" stroke="#fff" stroke-width="1.15"/>
          <text x="${ex}" y="${py + 10}" text-anchor="middle" font-size="8" font-weight="800" fill="#fff" style="pointer-events:none">${esc(ev.code || 'א')}</text>
        </g>`);
      });
    });
    return out.join('');
  }

  function bindEventPinClicks(scope, pinAttr, visEvents, onSelectBanner) {
    if (!scope) return;
    scope.querySelectorAll(`[${pinAttr}]`).forEach((g) => {
      g.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const item = (visEvents || [])[Number(g.getAttribute(pinAttr))];
        if (item && typeof onSelectBanner === 'function') {
          onSelectBanner(`<strong>📌 ${esc(fmtDateIl(item.date))} · ${esc(item.label || item.category)}:</strong> ${esc(item.summary || '')}`);
        }
      });
    });
  }

  function renderAfimilkLactationKpiHtml(cowData) {
    const k = (cowData && cowData.current_lactation_kpis) || null;
    if (!k) return '';
    const hasAny = [k.current_milk, k.peak_milk, k.persistency_pct, k.forecast_milk, k.current_ecm, k.current_scm]
      .some((v) => v != null);
    if (!hasAny) return '';
    const fInt = (v) => v == null ? '—' : fmtNum(v, 0);
    const fDec = (v) => v == null ? '—' : Number(v).toFixed(1);
    return `
      <div class="bck-lact-summary" dir="rtl">
        <div class="bck-lact-pair"><span class="lk-lbl">תנובה בתחלובה נוכחית</span><span class="lk-val">${fInt(k.current_milk)}</span></div>
        <div class="bck-lact-pair"><span class="lk-lbl">יצור צפוי</span><span class="lk-val">${fInt(k.expected_milk)}</span></div>
        <div class="bck-lact-pair"><span class="lk-lbl">תנובת חלב בפיק</span><span class="lk-val">${fDec(k.peak_milk)}</span></div>
        <div class="bck-lact-pair"><span class="lk-lbl">סה״כ יצור תחזית</span><span class="lk-val">${fInt(k.forecast_milk)}</span></div>
        <div class="bck-lact-pair"><span class="lk-lbl">ימים בתחלובה בפיק</span><span class="lk-val">${k.peak_dim != null ? esc(k.peak_dim) : '—'}</span></div>
        <div class="bck-lact-pair"><span class="lk-lbl">ח.מ.מ בתחלובה נוכחית (.ב.ח)</span><span class="lk-val">${fInt(k.current_ecm)}</span></div>
        <div class="bck-lact-pair"><span class="lk-lbl">התמדה %</span><span class="lk-val">${fDec(k.persistency_pct)}</span></div>
        <div class="bck-lact-pair"><span class="lk-lbl">ח.מ.ש. בתחלובה נוכחית (.ב.ח)</span><span class="lk-val">${fInt(k.current_scm)}</span></div>
      </div>
    `;
  }

  function injectCssOnce() {
    if (document.getElementById('bakaiChartKitCss')) return;
    const st = document.createElement('style');
    st.id = 'bakaiChartKitCss';
    st.textContent = `
      .bck-svg-wrap { position: relative; user-select: none; -webkit-user-select: none; touch-action: pan-y; }
      .bck-svg-wrap.bck-modal-mode { touch-action: none; cursor: crosshair; }
      .bck-tooltip {
        position: absolute; top: 8px; z-index: 25; pointer-events: none;
        background: rgba(17, 28, 45, 0.94); color: #fff; border-radius: 9px;
        padding: 6px 9px; font-size: 11.5px; line-height: 1.45; min-width: 140px; max-width: 240px;
        box-shadow: 0 8px 20px rgba(0,0,0,0.28); display: none; direction: rtl;
      }
      .bck-readout {
        margin-top: 7px; padding: 6px 10px; border-radius: 9px; background: #EFF4FA;
        border: 1px solid #B6C7DE; font-size: 12px; color: #1B365D;
        display: flex; flex-wrap: wrap; gap: 10px; align-items: center; min-height: 30px;
      }
      .bck-modal-bg {
        position: fixed; inset: 0; background: rgba(15,23,42,0.68); z-index: 1700;
        display: none; align-items: center; justify-content: center; padding: 10px;
      }
      .bck-modal-bg.open { display: flex; }
      .bck-modal-box {
        background: #fff; border-radius: 14px; width: 100%; max-width: 980px; max-height: 92vh;
        overflow: auto; padding: 14px 16px; direction: rtl; box-shadow: 0 22px 54px rgba(0,0,0,0.34);
      }
      .bck-toolbar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; justify-content: space-between; margin-bottom: 8px; }
      .bck-btn {
        border: 1px solid #CBD5E1; background: #fff; color: #1B365D; border-radius: 8px;
        padding: 4px 9px; font-size: 11.5px; font-weight: 800; cursor: pointer; font-family: inherit;
      }
      .bck-btn.active { background: #1B365D; color: #fff; border-color: #1B365D; }
      .bck-btn:hover:not(.active) { background: #EFF4FA; }
      .bck-rum-card {
        background: var(--surface, #fff); border: 1px solid var(--border, #D6DFEA);
        border-radius: 12px; padding: 11px 13px; margin: 10px 0;
      }
      .bck-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr)); gap: 8px; margin-bottom: 9px; }
      .bck-kpi { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 9px; padding: 6px 10px; }
      .bck-kpi .k-lbl { font-size: 11px; color: #52627A; font-weight: 700; }
      .bck-kpi .k-val { font-size: 14.5px; font-weight: 900; margin-top: 2px; font-variant-numeric: tabular-nums; }
      .bck-ev-banner {
        margin-top: 7px; padding: 7px 10px; border-radius: 9px; background: #EFF4FA;
        border: 1px solid #B6C7DE; font-size: 12px; color: #1B365D;
      }
      .bck-ev-checks {
        display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: center;
        padding: 5px 9px; margin: 6px 0; border-radius: 8px; background: #F8FAFC;
        border: 1px solid #E2E8F0;
      }
      .bck-ev-chk {
        display: inline-flex; align-items: center; gap: 4px; font-size: 11.5px;
        font-weight: 700; color: #1E293B; cursor: pointer; user-select: none;
      }
      .bck-ev-chk.empty { opacity: 0.6; }
      .bck-ev-chk input { margin: 0; accent-color: #1B365D; cursor: pointer; }
      .bck-ev-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; flex-shrink: 0; }
      .bck-lact-summary {
        display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 3px 18px;
        background: #FFFDE7; border: 1px solid #CBD5E1; border-radius: 9px;
        padding: 7px 12px; margin-bottom: 8px; font-size: 12.5px;
      }
      .bck-lact-pair {
        display: flex; align-items: baseline; justify-content: space-between; gap: 8px;
        padding: 2px 0; border-bottom: 1px dashed rgba(148,163,184,0.3);
      }
      .bck-lact-pair:nth-last-child(-n+2) { border-bottom: none; }
      .bck-lact-pair .lk-lbl { color: #111C2D; font-weight: 600; }
      .bck-lact-pair .lk-val { color: #1d4ed8; font-weight: 800; font-variant-numeric: tabular-nums; direction: ltr; }
      .bck-hr-fresh {
        display: inline-flex; align-items: center; gap: 5px; font-size: 11.5px; font-weight: 800;
        padding: 3px 9px; border-radius: 999px; margin-bottom: 7px;
      }
      .bck-hr-fresh.ok { background: #ECFDF5; color: #166534; border: 1px solid #86EFAC; }
      .bck-hr-fresh.warn { background: #FFFBEB; color: #92400E; border: 1px solid #FDE68A; }
      .bck-cow-hero {
        display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
        background: linear-gradient(135deg, #1B365D 0%, #2B4C7E 100%);
        color: #fff; padding: 10px 14px; border-radius: 12px;
        box-shadow: 0 3px 10px rgba(27, 54, 93, 0.16);
      }
      .bck-cow-hero-num {
        font-size: 22px; font-weight: 900; letter-spacing: -0.3px; line-height: 1.1;
      }
      .bck-cow-hero-grp {
        background: rgba(255, 255, 255, 0.18); color: #fff; border: 1px solid rgba(255, 255, 255, 0.34);
        padding: 4px 11px; border-radius: 999px; font-size: 13.5px; font-weight: 800;
      }
      .bck-cow-hero-meta {
        display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
        font-size: 12.5px; font-weight: 700; color: #E2E8F0;
        padding-inline-start: 6px; border-inline-start: 1px solid rgba(255, 255, 255, 0.25);
      }
      .bck-cow-hero-meta strong { color: #fff; }
      .bck-cow-hero-meta a, .bck-cow-hero-meta button {
        color: #93C5FD; font-weight: 800; text-decoration: underline; background: none;
        border: none; padding: 0; cursor: pointer; font-family: inherit; font-size: inherit;
      }
      @media (max-width: 560px) {
        .bck-lact-summary { grid-template-columns: 1fr; }
        .bck-lact-pair:nth-last-child(-n+2) { border-bottom: 1px dashed rgba(148,163,184,0.3); }
        .bck-lact-pair:last-child { border-bottom: none; }
      }
    `;
    document.head.appendChild(st);
  }

  function ensureZoomModal() {
    injectCssOnce();
    let bg = document.getElementById('bckChartZoomModal');
    if (bg) return bg;
    bg = document.createElement('div');
    bg.id = 'bckChartZoomModal';
    bg.className = 'bck-modal-bg';
    bg.innerHTML = `
      <div class="bck-modal-box">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px;">
          <strong id="bckZoomTitle" style="font-size:15px;color:#1B365D;"></strong>
          <button type="button" class="bck-btn" id="bckZoomCloseBtn">✕ סגור</button>
        </div>
        <div id="bckZoomBody"></div>
      </div>
    `;
    const closeFn = () => bg.classList.remove('open');
    bg.addEventListener('click', (e) => { if (e.target === bg) closeFn(); });
    bg.querySelector('#bckZoomCloseBtn').addEventListener('click', closeFn);
    document.body.appendChild(bg);
    return bg;
  }

  /**
   * Attach hover/touch crosshair, live cursor values tooltip, and optional click-to-zoom / drag-to-zoom / wheel-zoom.
   * opts:
   *  - wrapEl: container element wrapping <svg>
   *  - points: data array corresponding to indices
   *  - xAtIdx(i): SVG x coordinate
   *  - padL, padR, padT, pH, W: SVG layout metrics
   *  - getMarkers(pt): [{ y, color }] (SVG y coordinates for highlighted cursor dots)
   *  - formatTooltipHtml(pt): HTML lines for floating cursor tooltip
   *  - formatReadoutHtml(pt): HTML string for sticky bar below SVG (optional)
   *  - readoutEl: optional DOM node for readout
   *  - isModal: boolean (enables wheel + drag-to-zoom)
   *  - onOpenZoom(): callback on click when inline
   *  - onDragZoom(iStart, iEnd): callback when brushed in modal
   *  - onWheelZoom(factor, ratio): callback when wheeled in modal
   *  - ignoreSelector: selector for pins that handle their own click
   */
  function attachInteractiveChart(opts) {
    injectCssOnce();
    const wrap = opts.wrapEl;
    if (!wrap || !opts.points || !opts.points.length) return;
    const svg = wrap.querySelector('svg');
    if (!svg) return;

    wrap.classList.add('bck-svg-wrap');
    if (opts.isModal) wrap.classList.add('bck-modal-mode');
    else wrap.style.cursor = 'zoom-in';

    let tip = wrap.querySelector('.bck-tooltip');
    if (!tip) {
      tip = document.createElement('div');
      tip.className = 'bck-tooltip';
      wrap.appendChild(tip);
    }

    const ns = 'http://www.w3.org/2000/svg';
    let overlayG = svg.querySelector('.bck-xhair-g');
    if (!overlayG) {
      overlayG = document.createElementNS(ns, 'g');
      overlayG.setAttribute('class', 'bck-xhair-g');
      overlayG.style.pointerEvents = 'none';
      svg.appendChild(overlayG);
    }
    overlayG.innerHTML = `
      <rect class="bck-brush-rect" x="0" y="${opts.padT}" width="0" height="${opts.pH}" fill="rgba(37,99,235,0.16)" stroke="#2563EB" stroke-width="1" style="display:none;"/>
      <line class="bck-xhair-line" x1="0" y1="${opts.padT}" x2="0" y2="${opts.padT + opts.pH}" stroke="#1B365D" stroke-width="1.25" stroke-dasharray="3 2" opacity="0.7" style="display:none;"/>
      <g class="bck-xhair-dots"></g>
    `;
    const brushRect = overlayG.querySelector('.bck-brush-rect');
    const xLine = overlayG.querySelector('.bck-xhair-line');
    const dotsG = overlayG.querySelector('.bck-xhair-dots');

    const pts = opts.points;
    const clampX = (sx) => Math.max(opts.padL, Math.min(opts.W - opts.padR, sx));
    const clientToSvgX = (clientX) => {
      const r = svg.getBoundingClientRect();
      if (!r.width) return opts.padL;
      return ((clientX - r.left) / r.width) * opts.W;
    };
    const nearestIdx = (svgX) => {
      let best = 0, bestDist = Infinity;
      for (let i = 0; i < pts.length; i++) {
        const d = Math.abs(opts.xAtIdx(i) - svgX);
        if (d < bestDist) { bestDist = d; best = i; }
      }
      return best;
    };

    let lastIdx = -1;
    const showHoverAt = (clientX) => {
      const sx = clampX(clientToSvgX(clientX));
      const idx = nearestIdx(sx);
      const pt = pts[idx];
      if (!pt) return idx;
      const gx = opts.xAtIdx(idx);
      xLine.setAttribute('x1', gx.toFixed(1));
      xLine.setAttribute('x2', gx.toFixed(1));
      xLine.style.display = '';

      if (typeof opts.getMarkers === 'function') {
        const ms = opts.getMarkers(pt) || [];
        dotsG.innerHTML = ms.filter((m) => m && m.y != null && !Number.isNaN(m.y)).map((m) =>
          `<circle cx="${gx.toFixed(1)}" cy="${Number(m.y).toFixed(1)}" r="4.2" fill="${esc(m.color || '#1B365D')}" stroke="#fff" stroke-width="1.4"/>`
        ).join('');
      }

      if (typeof opts.formatTooltipHtml === 'function') {
        tip.innerHTML = opts.formatTooltipHtml(pt, idx);
        tip.style.display = 'block';
        const pct = (gx / opts.W) * 100;
        if (pct > 54) {
          tip.style.left = 'auto';
          tip.style.right = `${Math.max(2, 100 - pct + 2).toFixed(1)}%`;
        } else {
          tip.style.right = 'auto';
          tip.style.left = `${Math.max(2, pct + 2).toFixed(1)}%`;
        }
      }
      if (opts.readoutEl && typeof opts.formatReadoutHtml === 'function') {
        opts.readoutEl.innerHTML = opts.formatReadoutHtml(pt, idx);
      }
      lastIdx = idx;
      return idx;
    };

    const hideHover = () => {
      xLine.style.display = 'none';
      dotsG.innerHTML = '';
      tip.style.display = 'none';
    };

    let dragState = null;
    let lastDraggedAt = 0;

    wrap.addEventListener('pointerdown', (e) => {
      if (opts.ignoreSelector && e.target && e.target.closest && e.target.closest(opts.ignoreSelector)) return;
      if (e.button && e.button !== 0) return;
      const sx = clampX(clientToSvgX(e.clientX));
      dragState = {
        startClientX: e.clientX,
        startSvgX: sx,
        curSvgX: sx,
        moved: false,
        pointerType: e.pointerType || 'mouse',
      };
      showHoverAt(e.clientX);
    });

    wrap.addEventListener('pointermove', (e) => {
      const idx = showHoverAt(e.clientX);
      if (!dragState) return;
      const dx = Math.abs(e.clientX - dragState.startClientX);
      if (dx > 8) dragState.moved = true;
      const canBrush = opts.isModal && dragState.moved && typeof opts.onDragZoom === 'function' && (dragState.pointerType === 'mouse' || opts.touchBrush);
      if (canBrush) {
        dragState.curSvgX = clampX(clientToSvgX(e.clientX));
        const x0 = Math.min(dragState.startSvgX, dragState.curSvgX);
        const w = Math.abs(dragState.curSvgX - dragState.startSvgX);
        brushRect.setAttribute('x', x0.toFixed(1));
        brushRect.setAttribute('width', w.toFixed(1));
        brushRect.style.display = '';
      }
      void idx;
    });

    const finishPointer = (e) => {
      if (!dragState) return;
      const ds = dragState;
      dragState = null;
      brushRect.style.display = 'none';
      const canBrush = opts.isModal && ds.moved && typeof opts.onDragZoom === 'function' && (ds.pointerType === 'mouse' || opts.touchBrush);
      if (canBrush) {
        const i1 = nearestIdx(Math.min(ds.startSvgX, ds.curSvgX));
        const i2 = nearestIdx(Math.max(ds.startSvgX, ds.curSvgX));
        if (i2 - i1 >= 2) {
          lastDraggedAt = Date.now();
          opts.onDragZoom(i1, i2);
          return;
        }
      }
      if (!opts.isModal && !ds.moved && typeof opts.onOpenZoom === 'function') {
        if (opts.ignoreSelector && e.target && e.target.closest && e.target.closest(opts.ignoreSelector)) return;
        lastDraggedAt = Date.now();
        opts.onOpenZoom();
      }
    };

    wrap.addEventListener('pointerup', finishPointer);
    wrap.addEventListener('pointercancel', () => {
      dragState = null;
      brushRect.style.display = 'none';
    });
    wrap.addEventListener('mouseleave', () => {
      if (!dragState) hideHover();
    });
    if (!opts.isModal && typeof opts.onOpenZoom === 'function') {
      wrap.addEventListener('click', (e) => {
        if (Date.now() - lastDraggedAt < 350) return;
        if (opts.ignoreSelector && e.target && e.target.closest && e.target.closest(opts.ignoreSelector)) return;
        opts.onOpenZoom();
      });
    }

    if (opts.isModal && typeof opts.onWheelZoom === 'function') {
      wrap.addEventListener('wheel', (e) => {
        e.preventDefault();
        const sx = clampX(clientToSvgX(e.clientX));
        const ratio = Math.max(0, Math.min(1, (sx - opts.padL) / Math.max(1, opts.W - opts.padL - opts.padR)));
        const factor = e.deltaY < 0 ? 0.72 : 1.38;
        opts.onWheelZoom(factor, ratio);
      }, { passive: false });

      let pinchDist0 = 0;
      let pinchMidRatio = 0.5;
      wrap.addEventListener('touchstart', (e) => {
        if (e.touches && e.touches.length === 2) {
          pinchDist0 = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
          const midX = (e.touches[0].clientX + e.touches[1].clientX) / 2;
          const sx = clampX(clientToSvgX(midX));
          pinchMidRatio = Math.max(0, Math.min(1, (sx - opts.padL) / Math.max(1, opts.W - opts.padL - opts.padR)));
        }
      }, { passive: true });
      wrap.addEventListener('touchend', (e) => {
        if (pinchDist0 > 10 && e.changedTouches && e.changedTouches.length) {
          const touches = e.touches && e.touches.length === 2 ? e.touches : null;
          if (!touches) pinchDist0 = 0;
        }
      }, { passive: true });
      wrap.addEventListener('touchmove', (e) => {
        if (pinchDist0 > 10 && e.touches && e.touches.length === 2) {
          const d = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
          if (Math.abs(d - pinchDist0) > 24) {
            const factor = d > pinchDist0 ? 0.72 : 1.38;
            pinchDist0 = d;
            opts.onWheelZoom(factor, pinchMidRatio);
          }
        }
      }, { passive: true });
    }
    void lastIdx;
  }

  /**
   * Clean shared slice zoom/pan helper for time-series arrays.
   */
  function createSliceState(initialRange = 'ALL') {
    return { range: initialRange, zoomStartIdx: null, zoomEndIdx: null };
  }

  function applyRange(allAsc, st) {
    if (st.range === 'LAC' || st.range === 'ALL') return allAsc;
    const n = Number(st.range);
    return Number.isFinite(n) && n > 0 ? allAsc.slice(-n) : allAsc;
  }

  function getZoomedSlice(basePts, st) {
    if (st.zoomStartIdx == null || st.zoomEndIdx == null || !basePts.length) {
      return { pts: basePts, offset: 0 };
    }
    const s = Math.max(0, Math.min(basePts.length - 1, st.zoomStartIdx));
    const e = Math.max(s, Math.min(basePts.length - 1, st.zoomEndIdx));
    if (e - s < 2) return { pts: basePts, offset: 0 };
    return { pts: basePts.slice(s, e + 1), offset: s };
  }

  function zoomSliceBy(basePts, st, factor, anchorRatio = 0.5) {
    if (!basePts || basePts.length < 4) return;
    const curS = st.zoomStartIdx != null ? Math.max(0, st.zoomStartIdx) : 0;
    const curE = st.zoomEndIdx != null ? Math.min(basePts.length - 1, st.zoomEndIdx) : basePts.length - 1;
    const curSpan = curE - curS;
    if (factor < 1 && curSpan <= 4) return;
    let newSpan = Math.round(curSpan * factor);
    if (factor < 1 && newSpan >= curSpan) newSpan = Math.max(4, curSpan - 2);
    if (factor > 1 && newSpan <= curSpan) newSpan = curSpan + 2;
    if (newSpan >= basePts.length - 1) {
      st.zoomStartIdx = null;
      st.zoomEndIdx = null;
      return;
    }
    newSpan = Math.max(4, Math.min(basePts.length - 1, newSpan));
    const anchorIdx = curS + curSpan * Math.max(0, Math.min(1, anchorRatio));
    let n1 = Math.round(anchorIdx - newSpan * anchorRatio);
    n1 = Math.max(0, Math.min(basePts.length - 1 - newSpan, n1));
    st.zoomStartIdx = n1;
    st.zoomEndIdx = n1 + newSpan;
  }

  function panSliceBy(basePts, st, dir) {
    if (!basePts.length || st.zoomStartIdx == null || st.zoomEndIdx == null) return;
    const span = Math.max(3, st.zoomEndIdx - st.zoomStartIdx);
    const step = Math.max(1, Math.round(span * 0.35)) * dir;
    const n1 = Math.max(0, Math.min(basePts.length - 1 - span, st.zoomStartIdx + step));
    st.zoomStartIdx = n1;
    st.zoomEndIdx = n1 + span;
  }

  /**
   * Build normalized Eating & Rumination series from cow card payload.
   */
  function buildRuminationRows(cowData) {
    const map = new Map();
    ((cowData && cowData.rumination_history) || []).forEach((r) => {
      const d = String(r.report_date || '').slice(0, 10);
      if (!d) return;
      if (r.daily_rumination_min == null && r.daily_eating_min == null) return;
      map.set(d, {
        date: d,
        rumination_min: r.daily_rumination_min != null ? Number(r.daily_rumination_min) : null,
        eating_min: r.daily_eating_min != null ? Number(r.daily_eating_min) : null,
        rumin_dev_pct: r.rumin_deviation_pct != null ? Number(r.rumin_deviation_pct) : null,
        eating_dev_pct: r.eating_deviation_pct != null ? Number(r.eating_deviation_pct) : null,
        source: r.source_name || 'SAVEFILE',
      });
    });
    ((cowData && cowData.afimilk_metrics) || []).forEach((m) => {
      const d = String(m.report_date || '').slice(0, 10);
      if (!d || map.has(d)) return;
      if (m.rumination_minutes == null && m.eating_minutes == null) return;
      map.set(d, {
        date: d,
        rumination_min: m.rumination_minutes != null ? Number(m.rumination_minutes) : null,
        eating_min: m.eating_minutes != null ? Number(m.eating_minutes) : null,
        rumin_dev_pct: null,
        eating_dev_pct: null,
        source: 'Afimilk יומי',
      });
    });
    return Array.from(map.values()).sort((a, b) => a.date.localeCompare(b.date));
  }

  function devBadgeHtml(devPct) {
    if (devPct == null || Number.isNaN(devPct)) return '';
    const v = Number(devPct);
    const col = v <= -20 ? '#b91c1c' : v <= -10 ? '#b45309' : v >= 10 ? '#15803d' : '#52627A';
    const sign = v > 0 ? '+' : '';
    return `<span style="font-size:11.5px;font-weight:800;color:${col};">(${sign}${fmtNum(v, 0)}%)</span>`;
  }

  function buildRuminationSvgHtml(pts, chartEvents, bigMode, evFilterState) {
    if (!pts.length) {
      return {
        html: '<div style="text-align:center;padding:20px;color:#52627A;font-size:12.5px;">אין נתוני אכילה והעלאת גרה בטווח זה.</div>',
        meta: null,
      };
    }
    const vals = [];
    pts.forEach((p) => {
      if (p.rumination_min != null) vals.push(p.rumination_min);
      if (p.eating_min != null) vals.push(p.eating_min);
    });
    const maxMin = Math.max(600, ...(vals.length ? vals : [600])) * 1.08;
    const W = bigMode ? 760 : 590;
    const H = bigMode ? 290 : 210;
    const padL = 40, padR = 16, padT = 32, padB = 22;
    const pW = W - padL - padR, pH = H - padT - padB;
    const xAt = (i) => pts.length === 1 ? padL + pW / 2 : padL + (i / (pts.length - 1)) * pW;
    const yMin = (v) => padT + pH - (Math.max(0, Number(v)) / maxMin) * pH;

    const buildSegs = (fn) => {
      const segs = []; let cur = [];
      pts.forEach((p, i) => {
        const v = fn(p);
        if (v != null && !Number.isNaN(v)) cur.push(`${xAt(i).toFixed(1)},${yMin(v).toFixed(1)}`);
        else if (cur.length) { segs.push(cur); cur = []; }
      });
      if (cur.length) segs.push(cur);
      return segs;
    };

    const rSegs = buildSegs((p) => p.rumination_min);
    const eSegs = buildSegs((p) => p.eating_min);
    const minDate = pts[0].date, maxDate = pts[pts.length - 1].date;
    const visEvents = filterEventsByLayer(chartEvents, evFilterState).filter((ev) => ev.date >= minDate && ev.date <= maxDate);
    const xAtDate = (dt) => {
      let bi = pts.findIndex((p) => p.date >= dt);
      if (bi < 0) bi = pts.length - 1;
      return xAt(bi);
    };
    const evPins = buildEventPinsSvg(visEvents, xAtDate, padT, pH, 'data-bck-ev-idx', 3);

    const midDt = pts.length > 2 ? pts[Math.floor(pts.length / 2)].date : '';
    const ticks = [0, Math.round(maxMin / 2), Math.round(maxMin)];
    const hasAnyData = vals.length > 0;

    const html = `
      <div style="display:flex;gap:12px;flex-wrap:wrap;font-size:11.5px;margin-bottom:6px;align-items:center;">
        <strong style="color:#1d4ed8;">━━ העלאת גרה (דק׳/יום)</strong>
        <strong style="color:#15803d;">━━ אכילה (דק׳/יום)</strong>
        <span style="color:#52627A;">אירועים בטווח: ${visEvents.length}</span>
        ${!hasAnyData ? '<span style="color:#b45309;font-weight:700;">· אין נתוני אכילה/גרה בטווח (ציר הזמן עד היום)</span>' : ''}
      </div>
      <div data-bck-rum-wrap="1">
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;background:#fff;border:1px solid #D6DFEA;border-radius:10px;display:block;">
          ${ticks.map((tk) => `
            <line x1="${padL}" y1="${yMin(tk).toFixed(1)}" x2="${W - padR}" y2="${yMin(tk).toFixed(1)}" stroke="#f1f5f9"/>
            <text x="${padL - 5}" y="${(yMin(tk) + 3).toFixed(1)}" text-anchor="end" font-size="9.5" fill="#64748b">${tk}</text>
          `).join('')}
          <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + pH}" stroke="#e2e8f0"/>
          <line x1="${padL}" y1="${padT + pH}" x2="${W - padR}" y2="${padT + pH}" stroke="#cbd5e1"/>
          ${rSegs.map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#1d4ed8" stroke-width="2.1"/>`).join('')}
          ${eSegs.map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#15803d" stroke-width="2.1"/>`).join('')}
          ${!hasAnyData ? `<text x="${(padL + pW / 2).toFixed(1)}" y="${(padT + pH / 2).toFixed(1)}" text-anchor="middle" font-size="11.5" fill="#94a3b8">אין מדידות בטווח זה</text>` : ''}
          ${evPins}
          <text x="${padL}" y="${H - 5}" font-size="9.5" fill="#64748b">${esc(fmtDateIl(minDate))}</text>
          ${midDt ? `<text x="${padL + pW / 2}" y="${H - 5}" text-anchor="middle" font-size="9.5" fill="#64748b">${esc(fmtDateIl(midDt))}</text>` : ''}
          <text x="${W - padR}" y="${H - 5}" text-anchor="end" font-size="9.5" fill="#64748b">${esc(fmtDateIl(maxDate))}</text>
        </svg>
      </div>
    `;
    return { html, meta: { W, padL, padR, padT, pH, xAt, yMin, visEvents } };
  }

  function renderRuminationSection(opts) {
    injectCssOnce();
    const host = typeof opts.containerId === 'string' ? document.getElementById(opts.containerId) : opts.containerId;
    if (!host || !opts.cowData) return;

    const cowData = opts.cowData;
    const c = cowData.cow || {};
    const farmId = String(opts.farmId || cowData.farm_id || c.farm_id || '').trim();
    const farmTag = String(c.farm_tag || '').trim();
    const realRows = buildRuminationRows(cowData);
    const allRows = extendDailyRowsToToday(
      realRows,
      'date',
      (d) => ({ date: d, rumination_min: null, eating_min: null, rumin_dev_pct: null, eating_dev_pct: null, _isGap: true }),
      10,
    );
    let hourlyRows = Array.isArray(cowData.heat_graph_hourly) ? cowData.heat_graph_hourly : [];
    const chartEvents = cowData.chart_events || [];

    host.innerHTML = `<div data-bck-daily-rum="1"></div><div data-bck-hourly-rum="1"></div>`;
    const dailyHost = host.querySelector('[data-bck-daily-rum]');
    const hourlyHost = host.querySelector('[data-bck-hourly-rum]');

    const st = {
      range: opts.defaultRange || '90',
      view: 'chart',
      zoomStartIdx: null,
      zoomEndIdx: null,
      touchBrush: false,
      selectedEvBanner: '',
      evFilter: createEventFilterState(),
    };

    const bindRuminationHover = (scope, pts, meta, readoutEl, redrawFn, isModal, basePts, offset) => {
      if (!meta) return;
      const wrap = scope.querySelector('[data-bck-rum-wrap]');
      if (!wrap) return;
      attachInteractiveChart({
        wrapEl: wrap,
        points: pts,
        xAtIdx: meta.xAt,
        padL: meta.padL, padR: meta.padR, padT: meta.padT, pH: meta.pH, W: meta.W,
        isModal,
        touchBrush: st.touchBrush,
        readoutEl,
        ignoreSelector: '[data-bck-ev-idx]',
        getMarkers: (pt) => [
          pt.rumination_min != null ? { y: meta.yMin(pt.rumination_min), color: '#1d4ed8' } : null,
          pt.eating_min != null ? { y: meta.yMin(pt.eating_min), color: '#15803d' } : null,
        ],
        formatTooltipHtml: (pt) => `
          <div style="font-weight:900;border-bottom:1px solid rgba(255,255,255,0.18);padding-bottom:3px;margin-bottom:3px;">📅 ${esc(fmtDateIl(pt.date))}</div>
          <div>גרה: <strong style="color:#93c5fd;">${pt.rumination_min != null ? fmtNum(pt.rumination_min, 0) + ' דק׳' : '—'}</strong> ${pt.rumin_dev_pct != null ? `(${pt.rumin_dev_pct > 0 ? '+' : ''}${fmtNum(pt.rumin_dev_pct, 0)}%)` : ''}</div>
          <div>אכילה: <strong style="color:#86efac;">${pt.eating_min != null ? fmtNum(pt.eating_min, 0) + ' דק׳' : '—'}</strong> ${pt.eating_dev_pct != null ? `(${pt.eating_dev_pct > 0 ? '+' : ''}${fmtNum(pt.eating_dev_pct, 0)}%)` : ''}</div>
        `,
        formatReadoutHtml: (pt) => `
          <span>📅 <strong>${esc(fmtDateIl(pt.date))}</strong></span>
          <span>העלאת גרה: <strong style="color:#1d4ed8;">${pt.rumination_min != null ? fmtNum(pt.rumination_min, 0) + ' דק׳' : '—'}</strong> ${devBadgeHtml(pt.rumin_dev_pct)}</span>
          <span>אכילה: <strong style="color:#15803d;">${pt.eating_min != null ? fmtNum(pt.eating_min, 0) + ' דק׳' : '—'}</strong> ${devBadgeHtml(pt.eating_dev_pct)}</span>
        `,
        onOpenZoom: openModal,
        onDragZoom: isModal ? (i1, i2) => {
          st.zoomStartIdx = offset + i1;
          st.zoomEndIdx = offset + i2;
          redrawFn();
        } : null,
        onWheelZoom: isModal ? (factor, ratio) => {
          zoomSliceBy(basePts, st, factor, ratio);
          redrawFn();
        } : null,
      });

      bindEventPinClicks(scope, 'data-bck-ev-idx', meta.visEvents, (banner) => {
        st.selectedEvBanner = banner;
        redrawFn();
      });
    };

    const openModal = () => {
      const bg = ensureZoomModal();
      const title = bg.querySelector('#bckZoomTitle');
      const body = bg.querySelector('#bckZoomBody');
      title.textContent = `🍽️ גרף אכילה והעלאת גרה מוגדל · פרה #${farmTag}`;

      const drawZoom = () => {
        const basePts = applyRange(allRows, st);
        const { pts, offset } = getZoomedSlice(basePts, st);
        const { html, meta } = buildRuminationSvgHtml(pts, chartEvents, true, st.evFilter);
        const realPts = pts.filter((p) => !p._isGap);
        const lastPt = realPts.length ? realPts[realPts.length - 1] : null;
        body.innerHTML = `
          <div class="bck-toolbar">
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              ${['10', '30', '90', 'ALL'].map((rk) => `<button type="button" class="bck-btn ${st.range === rk ? 'active' : ''}" data-bck-r="${rk}">${rk === 'ALL' ? 'הכל' : rk + 'י׳'}</button>`).join('')}
            </div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              <button type="button" class="bck-btn" id="bckRumZIn" title="התקרב">➕ זום</button>
              <button type="button" class="bck-btn" id="bckRumZOut" title="התרחק">➖ התרחק</button>
              <button type="button" class="bck-btn" id="bckRumPanL" title="אחורה בזמן">▶</button>
              <button type="button" class="bck-btn" id="bckRumPanR" title="קדימה בזמן">◀</button>
              <button type="button" class="bck-btn ${st.touchBrush ? 'active' : ''}" id="bckRumTouchBrush" title="בנייד: גרור אצבע לבחירת חלק מהטווח">✂️ בחר טווח</button>
              ${st.zoomStartIdx != null ? '<button type="button" class="bck-btn" id="bckRumZReset">↺ איפוס</button>' : ''}
            </div>
          </div>
          ${renderEventCheckboxesHtml(st.evFilter, chartEvents)}
          ${html}
          <div class="bck-readout" id="bckRumReadout">
            ${lastPt
              ? `<span>${st.touchBrush ? 'גרור על הגרף לבחירת טווח · ' : 'הזז סמן או גרור טווח לזום · '}אחרון ${esc(fmtDateIl(lastPt.date))}: גרה <strong>${fmtNum(lastPt.rumination_min, 0)} דק׳</strong> · אכילה <strong>${fmtNum(lastPt.eating_min, 0)} דק׳</strong></span>`
              : 'אין נתונים בטווח זה'}
          </div>
          ${st.selectedEvBanner ? `<div class="bck-ev-banner">${st.selectedEvBanner}</div>` : ''}
        `;
        body.querySelectorAll('[data-bck-r]').forEach((b) => b.addEventListener('click', () => {
          st.range = b.getAttribute('data-bck-r'); st.zoomStartIdx = null; st.zoomEndIdx = null; drawZoom(); drawInline();
        }));
        bindEventCheckboxHandlers(body, st.evFilter, () => { drawZoom(); drawInline(); });
        body.querySelector('#bckRumZIn')?.addEventListener('click', () => { zoomSliceBy(basePts, st, 0.65, 0.5); drawZoom(); });
        body.querySelector('#bckRumZOut')?.addEventListener('click', () => { zoomSliceBy(basePts, st, 1.5, 0.5); drawZoom(); });
        body.querySelector('#bckRumPanL')?.addEventListener('click', () => { panSliceBy(basePts, st, -1); drawZoom(); });
        body.querySelector('#bckRumPanR')?.addEventListener('click', () => { panSliceBy(basePts, st, 1); drawZoom(); });
        body.querySelector('#bckRumTouchBrush')?.addEventListener('click', () => { st.touchBrush = !st.touchBrush; drawZoom(); });
        body.querySelector('#bckRumZReset')?.addEventListener('click', () => { st.zoomStartIdx = null; st.zoomEndIdx = null; drawZoom(); });
        bindRuminationHover(body, pts, meta, body.querySelector('#bckRumReadout'), drawZoom, true, basePts, offset);
      };
      drawZoom();
      bg.classList.add('open');
    };

    const drawInline = () => {
      const basePts = applyRange(allRows, st);
      const latest = realRows.length ? realRows[realRows.length - 1] : null;
      let bodyHtml = '';
      let chartMeta = null;

      if (st.view === 'table') {
        const rev = basePts.filter((r) => !r._isGap).reverse().slice(0, 120);
        bodyHtml = rev.length ? `
          <div style="max-height:240px;overflow:auto;border:1px solid #e2e8f0;border-radius:8px;">
            <table style="width:100%;border-collapse:collapse;font-size:12px;">
              <thead><tr><th>תאריך</th><th style="color:#1d4ed8;">העלאת גרה (דק׳)</th><th>סטייה גרה</th><th style="color:#15803d;">אכילה (דק׳)</th><th>סטייה אכילה</th></tr></thead>
              <tbody>${rev.map((r) => `<tr>
                <td>${esc(fmtDateIl(r.date))}</td>
                <td style="font-weight:800;color:#1d4ed8;">${r.rumination_min != null ? fmtNum(r.rumination_min, 0) : '—'}</td>
                <td>${devBadgeHtml(r.rumin_dev_pct) || '—'}</td>
                <td style="font-weight:800;color:#15803d;">${r.eating_min != null ? fmtNum(r.eating_min, 0) : '—'}</td>
                <td>${devBadgeHtml(r.eating_dev_pct) || '—'}</td>
              </tr>`).join('')}</tbody>
            </table>
          </div>` : '<div style="text-align:center;padding:14px;color:#52627A;font-size:12.5px;">אין נתוני אכילה והעלאת גרה בטווח זה.</div>';
      } else {
        const built = buildRuminationSvgHtml(basePts, chartEvents, false, st.evFilter);
        bodyHtml = renderEventCheckboxesHtml(st.evFilter, chartEvents) +
          built.html +
          '<div style="font-size:11px;color:#64748b;margin-top:5px;">💡 העבר סמן לערכים מדויקים, לחץ על סימן אירוע לפרטים, או לחץ על הגרף להגדלה וזום.</div>';
        chartMeta = built.meta;
      }

      dailyHost.innerHTML = `
        <div class="bck-rum-card">
          <div class="bck-toolbar">
            <strong style="font-size:14px;color:#1B365D;">🍽️ אכילה והעלאת גרה (רומינציה) ${realRows.length ? `<span style="font-size:12px;font-weight:600;color:#52627A;">(${realRows.length} ימים)</span>` : ''}</strong>
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              ${['10', '30', '90', 'ALL'].map((rk) => `<button type="button" class="bck-btn ${st.range === rk ? 'active' : ''}" data-bck-ir="${rk}">${rk === 'ALL' ? 'הכל' : rk + 'י׳'}</button>`).join('')}
              <button type="button" class="bck-btn ${st.view === 'chart' ? 'active' : ''}" data-bck-iv="chart">גרף</button>
              <button type="button" class="bck-btn ${st.view === 'table' ? 'active' : ''}" data-bck-iv="table">טבלה</button>
              <button type="button" class="bck-btn" id="bckRumZoomBtn">🔍 הגדל</button>
            </div>
          </div>
          ${latest ? `
            <div class="bck-kpis">
              <div class="bck-kpi">
                <div class="k-lbl">העלאת גרה (${esc(fmtDateIl(latest.date))})</div>
                <div class="k-val" style="color:#1d4ed8;">${latest.rumination_min != null ? fmtNum(latest.rumination_min, 0) + ' דק׳' : '—'} ${devBadgeHtml(latest.rumin_dev_pct)}</div>
              </div>
              <div class="bck-kpi">
                <div class="k-lbl">זמן אכילה (${esc(fmtDateIl(latest.date))})</div>
                <div class="k-val" style="color:#15803d;">${latest.eating_min != null ? fmtNum(latest.eating_min, 0) + ' דק׳' : '—'} ${devBadgeHtml(latest.eating_dev_pct)}</div>
              </div>
            </div>
          ` : ''}
          ${bodyHtml}
          ${st.selectedEvBanner ? `<div class="bck-ev-banner">${st.selectedEvBanner}</div>` : ''}
        </div>
      `;

      dailyHost.querySelectorAll('[data-bck-ir]').forEach((b) => b.addEventListener('click', () => {
        st.range = b.getAttribute('data-bck-ir'); st.zoomStartIdx = null; st.zoomEndIdx = null; drawInline();
      }));
      dailyHost.querySelectorAll('[data-bck-iv]').forEach((b) => b.addEventListener('click', () => {
        st.view = b.getAttribute('data-bck-iv'); drawInline();
      }));
      bindEventCheckboxHandlers(dailyHost, st.evFilter, drawInline);
      dailyHost.querySelector('#bckRumZoomBtn')?.addEventListener('click', openModal);
      if (chartMeta) {
        bindRuminationHover(dailyHost, basePts, chartMeta, null, drawInline, false, basePts, 0);
      }
    };

    const renderHourlySection = () => {
      const canTriggerLive = Boolean(farmId && /^\d+$/.test(farmTag));
      if (!hourlyHost) return;
      const hSt = {
        view: 'chart',
        busy: false,
        statusHtml: '',
        zoomStartIdx: null,
        zoomEndIdx: null,
        touchBrush: false,
        selectedEvBanner: '',
        evFilter: createEventFilterState(),
      };

      const extendHourlyToNow = (raw) => {
        const nowH = nowHourIl();
        const sorted = [...(raw || [])]
          .filter((r) => r && r.hour_ts)
          .sort((a, b) => String(a.hour_ts).localeCompare(String(b.hour_ts)));
        if (!sorted.length) {
          const out = [];
          for (let i = 71; i >= 0; i--) {
            out.push({ hour_ts: addHoursTs(nowH, -i), hour_index: null, heat_index: null, rumination_dev: null, eating_dev: null, _isGap: true });
          }
          return out;
        }
        const out = [...sorted];
        const lastTs = String(out[out.length - 1].hour_ts).slice(0, 13) + ':00';
        if (lastTs < nowH) {
          let cur = addHoursTs(lastTs, 1);
          const minStart = addHoursTs(nowH, -74);
          if (cur < minStart) cur = minStart;
          let guard = 0;
          while (cur <= nowH && guard < 80) {
            out.push({ hour_ts: cur, hour_index: null, heat_index: null, rumination_dev: null, eating_dev: null, _isGap: true });
            cur = addHoursTs(cur, 1);
            guard++;
          }
        }
        return out.slice(-75);
      };

      const parseTsUtcMs = (ts) => {
        const m = String(ts || '').match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
        return m ? Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5])) : NaN;
      };
      const fmtHour = (ts) => {
        const m = String(ts || '').match(/(\d{4})-(\d{2})-(\d{2})[ T](\d{2}:\d{2})/);
        return m ? `${m[3]}/${m[2]} ${m[4]}` : String(ts || '—');
      };
      const devColor = (v) => v == null ? '#64748b' : (Number(v) < 0 ? '#dc2626' : '#15803d');

      const buildHourlySvgHtml = (pts, bigMode) => {
        const W = bigMode ? 760 : 590, H = bigMode ? 305 : 225;
        const padL = 38, padR = 38, padT = 30, padB = 34;
        const pW = W - padL - padR, pH = H - padT - padB;
        const xAt = (i) => pts.length === 1 ? padL + pW / 2 : padL + (i / (pts.length - 1)) * pW;
        const heatVals = pts.map((p) => p.heat_index).filter((v) => v != null).map(Number);
        const devVals = [];
        pts.forEach((p) => { if (p.rumination_dev != null) devVals.push(Number(p.rumination_dev)); if (p.eating_dev != null) devVals.push(Number(p.eating_dev)); });
        const hMin = heatVals.length ? Math.min(...heatVals, 0) : -50;
        const hMax = Math.max(heatVals.length ? Math.max(...heatVals, 20) : 50, hMin + 10);
        const dAbs = Math.max(10, ...devVals.map((v) => Math.abs(v)));
        const yHeat = (v) => padT + pH - ((Number(v) - hMin) / (hMax - hMin)) * pH;
        const yDev = (v) => padT + pH - ((Number(v) + dAbs) / (2 * dAbs)) * pH;
        const buildSegs = (fn, ys) => {
          const segs = []; let cur = [];
          pts.forEach((p, i) => {
            const v = fn(p);
            if (v != null && !Number.isNaN(Number(v))) cur.push(`${xAt(i).toFixed(1)},${ys(v).toFixed(1)}`);
            else if (cur.length) { segs.push(cur); cur = []; }
          });
          if (cur.length) segs.push(cur);
          return segs;
        };
        const minDate = String(pts[0].hour_ts).slice(0, 10);
        const maxDate = String(pts[pts.length - 1].hour_ts).slice(0, 10);
        const visEvents = filterEventsByLayer(chartEvents, hSt.evFilter).filter((ev) => ev.date >= minDate && ev.date <= maxDate);
        const xAtDate = (dt) => {
          const targetTs = `${dt} 12:00`;
          let bi = pts.findIndex((p) => String(p.hour_ts) >= targetTs);
          if (bi < 0) bi = pts.findIndex((p) => String(p.hour_ts).slice(0, 10) >= dt);
          if (bi < 0) bi = pts.length - 1;
          return xAt(bi);
        };
        const evPins = buildEventPinsSvg(visEvents, xAtDate, padT, pH, 'data-bck-hev-idx', 2);
        const zeroDevY = yDev(0).toFixed(1);
        const hasAnyData = heatVals.length > 0 || devVals.length > 0;

        // Every 3 hours grid + prominent X-axis hour labels (+ DD/MM at 00:00)
        const grid3hParts = [];
        pts.forEach((p, i) => {
          const hm = String(p.hour_ts || '').match(/(\d{4})-(\d{2})-(\d{2})[ T](\d{2})/);
          if (!hm) return;
          const hhNum = Number(hm[4]);
          if (hhNum % 3 !== 0) return;
          const gx = xAt(i).toFixed(1);
          const isMidnight = hhNum === 0;
          grid3hParts.push(
            `<line x1="${gx}" y1="${padT}" x2="${gx}" y2="${padT + pH}" stroke="${isMidnight ? '#94a3b8' : '#e2e8f0'}" stroke-width="${isMidnight ? '1.15' : '0.85'}" ${isMidnight ? 'stroke-dasharray="3 2"' : ''}/>` +
            `<text x="${gx}" y="${padT + pH + 12}" text-anchor="middle" font-size="${bigMode ? '10.5' : '10'}" font-weight="800" fill="${isMidnight ? '#0f172a' : '#1B365D'}">${hm[4]}</text>` +
            (isMidnight ? `<text x="${gx}" y="${padT + pH + 24}" text-anchor="middle" font-size="9" font-weight="800" fill="#475569">${hm[3]}/${hm[2]}</text>` : '')
          );
        });

        const html = `
          <div style="display:flex;gap:12px;flex-wrap:wrap;font-size:11.5px;margin-bottom:6px;align-items:center;">
            <strong style="color:#ea580c;">━━ מדד ייחום</strong>
            <strong style="color:#6d28d9;">━━ חריגה בהעלאת גרה</strong>
            <strong style="color:#15803d;">━━ חריגה באכילה</strong>
            <span style="color:#52627A;">גריד כל 3 ש׳ · אירועים בטווח: ${visEvents.length}</span>
            ${!hasAnyData ? '<span style="color:#b45309;font-weight:700;">· טרם נמשך גרף שעתי עדכני (ציר עד היום)</span>' : ''}
          </div>
          <div data-bck-hourly-wrap="1">
            <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;background:#fff;border:1px solid #D6DFEA;border-radius:10px;display:block;">
              ${grid3hParts.join('')}
              <line x1="${padL}" y1="${zeroDevY}" x2="${W - padR}" y2="${zeroDevY}" stroke="#cbd5e1" stroke-dasharray="3 3"/>
              <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + pH}" stroke="#e2e8f0"/>
              <line x1="${W - padR}" y1="${padT}" x2="${W - padR}" y2="${padT + pH}" stroke="#e2e8f0"/>
              <line x1="${padL}" y1="${padT + pH}" x2="${W - padR}" y2="${padT + pH}" stroke="#cbd5e1"/>
              <text x="${padL - 4}" y="${padT + 9}" text-anchor="end" font-size="9.5" fill="#ea580c">${Math.round(hMax)}</text>
              <text x="${padL - 4}" y="${padT + pH}" text-anchor="end" font-size="9.5" fill="#ea580c">${Math.round(hMin)}</text>
              <text x="${W - padR + 4}" y="${padT + 9}" font-size="9.5" fill="#6d28d9">+${Math.round(dAbs)}</text>
              <text x="${W - padR + 4}" y="${padT + pH}" font-size="9.5" fill="#dc2626">-${Math.round(dAbs)}</text>
              ${buildSegs((p) => p.heat_index, yHeat).map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#ea580c" stroke-width="2.1"/>`).join('')}
              ${buildSegs((p) => p.rumination_dev, yDev).map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#6d28d9" stroke-width="2"/>`).join('')}
              ${buildSegs((p) => p.eating_dev, yDev).map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#15803d" stroke-width="2"/>`).join('')}
              ${!hasAnyData ? `<text x="${(padL + pW / 2).toFixed(1)}" y="${(padT + pH / 2).toFixed(1)}" text-anchor="middle" font-size="11.5" fill="#94a3b8">טרם נמשך גרף שעתי לפרה זו</text>` : ''}
              ${evPins}
            </svg>
          </div>
        `;
        return { html, meta: { W, padL, padR, padT, pH, xAt, yHeat, yDev, visEvents } };
      };

      const bindHourlyInteraction = (scope, pts, meta, readoutEl, redrawFn, isModal, basePts, offset) => {
        if (!meta) return;
        const wrapH = scope.querySelector('[data-bck-hourly-wrap]');
        if (!wrapH) return;
        attachInteractiveChart({
          wrapEl: wrapH,
          points: pts,
          xAtIdx: meta.xAt,
          padL: meta.padL, padR: meta.padR, padT: meta.padT, pH: meta.pH, W: meta.W,
          isModal,
          touchBrush: hSt.touchBrush,
          readoutEl,
          ignoreSelector: '[data-bck-hev-idx]',
          getMarkers: (pt) => [
            pt.heat_index != null ? { y: meta.yHeat(pt.heat_index), color: '#ea580c' } : null,
            pt.rumination_dev != null ? { y: meta.yDev(pt.rumination_dev), color: '#6d28d9' } : null,
            pt.eating_dev != null ? { y: meta.yDev(pt.eating_dev), color: '#15803d' } : null,
          ],
          formatTooltipHtml: (pt) => `
            <div style="font-weight:900;border-bottom:1px solid rgba(255,255,255,0.18);padding-bottom:3px;margin-bottom:3px;">⏱️ ${esc(fmtHour(pt.hour_ts))}${pt.hour_index != null ? ` (שעה ${esc(pt.hour_index)})` : ''}</div>
            <div>מדד ייחום: <strong style="color:#fdba74;">${pt.heat_index != null ? fmtNum(pt.heat_index, 0) : '—'}</strong></div>
            <div>חריגה בגרה: <strong style="color:#c4b5fd;">${pt.rumination_dev != null ? (pt.rumination_dev > 0 ? '+' : '') + fmtNum(pt.rumination_dev, 2) : '—'}</strong></div>
            <div>חריגה באכילה: <strong style="color:#86efac;">${pt.eating_dev != null ? (pt.eating_dev > 0 ? '+' : '') + fmtNum(pt.eating_dev, 2) : '—'}</strong></div>
          `,
          formatReadoutHtml: (pt) => `
            <span>⏱️ <strong>${esc(fmtHour(pt.hour_ts))}</strong></span>
            <span>ייחום: <strong style="color:#ea580c;">${pt.heat_index != null ? fmtNum(pt.heat_index, 0) : '—'}</strong></span>
            <span>גרה: <strong style="color:#6d28d9;">${pt.rumination_dev != null ? (pt.rumination_dev > 0 ? '+' : '') + fmtNum(pt.rumination_dev, 2) : '—'}</strong></span>
            <span>אכילה: <strong style="color:#15803d;">${pt.eating_dev != null ? (pt.eating_dev > 0 ? '+' : '') + fmtNum(pt.eating_dev, 2) : '—'}</strong></span>
          `,
          onOpenZoom: openHourlyModal,
          onDragZoom: isModal ? (i1, i2) => {
            hSt.zoomStartIdx = offset + i1;
            hSt.zoomEndIdx = offset + i2;
            redrawFn();
          } : null,
          onWheelZoom: isModal ? (factor, ratio) => {
            zoomSliceBy(basePts, hSt, factor, ratio);
            redrawFn();
          } : null,
        });
        bindEventPinClicks(scope, 'data-bck-hev-idx', meta.visEvents, (banner) => {
          hSt.selectedEvBanner = banner;
          redrawFn();
        });
      };

      const openHourlyModal = () => {
        const bg = ensureZoomModal();
        const title = bg.querySelector('#bckZoomTitle');
        const body = bg.querySelector('#bckZoomBody');
        title.textContent = `⏱️ גרף שעתי ייחום, גרה ואכילה מוגדל · פרה #${farmTag}`;

        const drawZoom = () => {
          const basePts = extendHourlyToNow(hourlyRows);
          const { pts, offset } = getZoomedSlice(basePts, hSt);
          const built = buildHourlySvgHtml(pts, true);
          const realPts = pts.filter((p) => !p._isGap);
          const lastH = realPts.length ? realPts[realPts.length - 1] : null;
          body.innerHTML = `
            <div class="bck-toolbar">
              <span style="font-size:12px;color:#52627A;font-weight:700;">טווח: ${pts.length} שעות עד ${esc(fmtHour(pts[pts.length - 1].hour_ts))}</span>
              <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
                <button type="button" class="bck-btn" id="bckHrZIn">➕ זום</button>
                <button type="button" class="bck-btn" id="bckHrZOut">➖ התרחק</button>
                <button type="button" class="bck-btn" id="bckHrPanL">▶</button>
                <button type="button" class="bck-btn" id="bckHrPanR">◀</button>
                <button type="button" class="bck-btn ${hSt.touchBrush ? 'active' : ''}" id="bckHrTouchBrush">✂️ בחר טווח</button>
                ${hSt.zoomStartIdx != null ? '<button type="button" class="bck-btn" id="bckHrZReset">↺ איפוס</button>' : ''}
              </div>
            </div>
            ${renderEventCheckboxesHtml(hSt.evFilter, chartEvents)}
            ${built.html}
            <div class="bck-readout" id="bckHrReadout">
              ${lastH
                ? `<span>${hSt.touchBrush ? 'גרור על הגרף לבחירת טווח · ' : 'הזז סמן או גרור טווח לזום · '}אחרון ${esc(fmtHour(lastH.hour_ts))}: ייחום <strong>${lastH.heat_index != null ? fmtNum(lastH.heat_index, 0) : '—'}</strong> · גרה <strong>${lastH.rumination_dev != null ? fmtNum(lastH.rumination_dev, 2) : '—'}</strong></span>`
                : 'אין נתונים שעתיים בטווח זה'}
            </div>
            ${hSt.selectedEvBanner ? `<div class="bck-ev-banner">${hSt.selectedEvBanner}</div>` : ''}
          `;
          const baseAll = extendHourlyToNow(hourlyRows);
          bindEventCheckboxHandlers(body, hSt.evFilter, () => { drawZoom(); drawHourly(); });
          body.querySelector('#bckHrZIn')?.addEventListener('click', () => { zoomSliceBy(baseAll, hSt, 0.65, 0.5); drawZoom(); });
          body.querySelector('#bckHrZOut')?.addEventListener('click', () => { zoomSliceBy(baseAll, hSt, 1.5, 0.5); drawZoom(); });
          body.querySelector('#bckHrPanL')?.addEventListener('click', () => { panSliceBy(baseAll, hSt, -1); drawZoom(); });
          body.querySelector('#bckHrPanR')?.addEventListener('click', () => { panSliceBy(baseAll, hSt, 1); drawZoom(); });
          body.querySelector('#bckHrTouchBrush')?.addEventListener('click', () => { hSt.touchBrush = !hSt.touchBrush; drawZoom(); });
          body.querySelector('#bckHrZReset')?.addEventListener('click', () => { hSt.zoomStartIdx = null; hSt.zoomEndIdx = null; drawZoom(); });
          bindHourlyInteraction(body, pts, built.meta, body.querySelector('#bckHrReadout'), drawZoom, true, baseAll, offset);
        };
        drawZoom();
        bg.classList.add('open');
      };

      const setHourlyStatus = (msg, tone) => {
        const bg = tone === 'ok' ? '#ecfdf5' : tone === 'err' ? '#fef2f2' : '#eff6ff';
        const fg = tone === 'ok' ? '#166534' : tone === 'err' ? '#b91c1c' : '#1e40af';
        const bd = tone === 'ok' ? '#86efac' : tone === 'err' ? '#fecaca' : '#bfdbfe';
        hSt.statusHtml = msg
          ? `<div style="margin-bottom:8px;padding:7px 10px;border-radius:8px;font-size:12px;font-weight:700;background:${bg};color:${fg};border:1px solid ${bd};">${msg}</div>`
          : '';
        const slot = hourlyHost.querySelector('#bckHourlyStatusHost');
        if (slot) slot.innerHTML = hSt.statusHtml;
      };

      const drawHourly = () => {
        const pts = extendHourlyToNow(hourlyRows);
        const realPts = pts.filter((r) => !r._isGap);
        const latestH = realPts.length
          ? ([...realPts].reverse().find((r) => r.heat_index != null || r.rumination_dev != null || r.eating_dev != null) || realPts[realPts.length - 1])
          : null;
        const nowMs = parseTsUtcMs(nowHourIl());
        const lastMs = latestH ? parseTsUtcMs(latestH.hour_ts) : NaN;
        const ageHours = (Number.isFinite(nowMs) && Number.isFinite(lastMs)) ? (nowMs - lastMs) / 3600000 : Infinity;
        const has18hFresh = ageHours <= 18 && ageHours >= -2;
        const freshPillHtml = has18hFresh
          ? `<div class="bck-hr-fresh ok">🟢 גרף ייחום זמין מה־18 שעות האחרונות · עדכון אחרון: ${esc(fmtHour(latestH.hour_ts))}</div>`
          : (latestH
            ? `<div class="bck-hr-fresh warn">🟠 אין נתונים מה־18 שעות האחרונות · עדכון אחרון: ${esc(fmtHour(latestH.hour_ts))}</div>`
            : `<div class="bck-hr-fresh warn">⚪ אין נתוני גרף ייחום מה־18 שעות האחרונות</div>`);
        let innerHtml = '';
        let hMeta = null;

        if (hSt.view === 'table') {
          const revH = [...realPts].reverse();
          innerHtml = revH.length ? `
            <div style="max-height:220px;overflow:auto;border:1px solid #e2e8f0;border-radius:8px;">
              <table style="width:100%;border-collapse:collapse;font-size:12px;">
                <thead><tr><th>תאריך ושעה</th><th>שעה #</th><th style="color:#ea580c;">מדד ייחום</th><th style="color:#6d28d9;">חריגת גרה</th><th style="color:#15803d;">חריגת אכילה</th></tr></thead>
                <tbody>${revH.map((r) => `<tr>
                  <td>${esc(fmtHour(r.hour_ts))}</td>
                  <td>${esc(r.hour_index ?? '—')}</td>
                  <td style="font-weight:800;color:#ea580c;">${r.heat_index != null ? fmtNum(r.heat_index, 0) : '—'}</td>
                  <td style="font-weight:800;color:${devColor(r.rumination_dev)};">${r.rumination_dev != null ? (r.rumination_dev > 0 ? '+' : '') + fmtNum(r.rumination_dev, 2) : '—'}</td>
                  <td style="font-weight:800;color:${devColor(r.eating_dev)};">${r.eating_dev != null ? (r.eating_dev > 0 ? '+' : '') + fmtNum(r.eating_dev, 2) : '—'}</td>
                </tr>`).join('')}</tbody>
              </table>
            </div>` : '<div style="text-align:center;padding:12px;color:#52627A;font-size:12.5px;">טרם נמשך גרף שעתי מאפימילק לפרה זו.</div>';
        } else {
          const built = buildHourlySvgHtml(pts, false);
          innerHtml = renderEventCheckboxesHtml(hSt.evFilter, chartEvents) +
            built.html +
            '<div style="font-size:11px;color:#64748b;margin-top:5px;">💡 העבר סמן לערכים מדויקים, לחץ על סימן אירוע לפרטים, או לחץ על הגרף להגדלה וזום.</div>';
          hMeta = built.meta;
        }

        hourlyHost.innerHTML = `
          <div class="bck-rum-card">
            <div class="bck-toolbar">
              <strong style="font-size:14px;color:#1B365D;">⏱️ גרף ייחום, גרה ואכילה שעתי (אפיפארם) ${realPts.length ? `<span style="font-size:12px;font-weight:600;color:#52627A;">(${realPts.length} ש׳)</span>` : ''}</strong>
              <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
                ${canTriggerLive ? `<button type="button" class="bck-btn" id="bckHourlyRefreshBtn" ${hSt.busy ? 'disabled' : ''} style="background:#eef4ff;border-color:#93c5fd;color:#1d4ed8;font-weight:800;">${hSt.busy ? '⏳ מפיק מאפימילק...' : '🔄 הפק גרף שעתי עדכני'}</button>` : ''}
                <button type="button" class="bck-btn ${hSt.view === 'chart' ? 'active' : ''}" data-bck-hv="chart">גרף</button>
                <button type="button" class="bck-btn ${hSt.view === 'table' ? 'active' : ''}" data-bck-hv="table">טבלה</button>
                <button type="button" class="bck-btn" id="bckHrZoomBtn">🔍 הגדל</button>
              </div>
            </div>
            ${freshPillHtml}
            <div id="bckHourlyStatusHost">${hSt.statusHtml}</div>
            ${latestH ? `
              <div class="bck-kpis">
                <div class="bck-kpi">
                  <div class="k-lbl">מדד ייחום (${esc(fmtHour(latestH.hour_ts))})</div>
                  <div class="k-val" style="color:#ea580c;">${latestH.heat_index != null ? fmtNum(latestH.heat_index, 0) : '—'}</div>
                </div>
                <div class="bck-kpi">
                  <div class="k-lbl">חריגה בגרה (${esc(fmtHour(latestH.hour_ts))})</div>
                  <div class="k-val" style="color:#6d28d9;">${latestH.rumination_dev != null ? (latestH.rumination_dev > 0 ? '+' : '') + fmtNum(latestH.rumination_dev, 2) : '—'}</div>
                </div>
                <div class="bck-kpi">
                  <div class="k-lbl">חריגה באכילה (${esc(fmtHour(latestH.hour_ts))})</div>
                  <div class="k-val" style="color:#15803d;">${latestH.eating_dev != null ? (latestH.eating_dev > 0 ? '+' : '') + fmtNum(latestH.eating_dev, 2) : '—'}</div>
                </div>
              </div>
            ` : ''}
            ${innerHtml}
            ${hSt.selectedEvBanner ? `<div class="bck-ev-banner">${hSt.selectedEvBanner}</div>` : ''}
          </div>
        `;
        hourlyHost.querySelectorAll('[data-bck-hv]').forEach((b) => b.addEventListener('click', () => {
          hSt.view = b.getAttribute('data-bck-hv');
          drawHourly();
        }));
        bindEventCheckboxHandlers(hourlyHost, hSt.evFilter, drawHourly);
        hourlyHost.querySelector('#bckHrZoomBtn')?.addEventListener('click', openHourlyModal);
        const trigBtn = hourlyHost.querySelector('#bckHourlyRefreshBtn');
        if (trigBtn) {
          trigBtn.addEventListener('click', async () => {
            if (hSt.busy || !canTriggerLive) return;
            hSt.busy = true;
            drawHourly();
            setHourlyStatus(`⏳ שולח בקשה מיידית לרובוט אפיפארם עבור פרה #${esc(farmTag)}...`, 'info');
            try {
              const r = await fetch(`/api/farms/${encodeURIComponent(farmId)}/afimilk-rumination/run`, {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ cows: [farmTag], skip_existing: false, settle_ms: 4000, graph_timeout_sec: 22 }),
              });
              const jr = await r.json().catch(() => ({}));
              if (!r.ok || !jr.run_id) {
                throw new Error(jr.detail || (r.status === 403 ? 'אין הרשאה להפעלת הרובוט (נדרש קוד עובד או מנהל).' : `שגיאה ${r.status}`));
              }
              const runId = jr.run_id;
              setHourlyStatus(`🤖 המשימה נשלחה לתחנת הרפת — מריץ שאיבה עבור פרה #${esc(farmTag)} (נא לא להזיז עכבר בתחנה)...`, 'info');
              let finalRun = null;
              for (let poll = 0; poll < 36; poll++) {
                await new Promise((res) => setTimeout(res, 2500));
                const pr = await fetch(`/api/farms/${encodeURIComponent(farmId)}/afimilk-rumination/runs/${encodeURIComponent(runId)}`, {
                  credentials: 'same-origin',
                });
                const pd = await pr.json().catch(() => ({}));
                if (!pr.ok) continue;
                const rst = String(pd.status || '');
                const jst = String(pd.job_status || '');
                if ((rst === 'completed' || rst === 'partial') && (pd.db_synced || poll >= 33)) {
                  finalRun = pd;
                  break;
                }
                if (rst === 'failed' || rst === 'no_graph_data' || rst === 'stopped_by_user' || rst === 'skipped_busy') {
                  finalRun = pd;
                  break;
                }
                if (!pd.completed_at && (jst === 'failed' || jst === 'human_aborted')) {
                  finalRun = { ...pd, status: jst === 'human_aborted' ? 'stopped_by_user' : 'failed' };
                  break;
                }
              }
              if (!finalRun) {
                setHourlyStatus('⏳ הרובוט עדיין פועל בתחנה — בדוק שוב בעוד חצי דקה או פתח מחדש את הכרטיס.', 'info');
              } else if (finalRun.status === 'completed' || finalRun.status === 'partial') {
                const ar = await fetch(`/api/farms/${encodeURIComponent(farmId)}/animals/${encodeURIComponent(farmTag)}?fresh=1`, {
                  credentials: 'same-origin',
                });
                if (ar.ok) {
                  const freshCow = await ar.json().catch(() => null);
                  if (freshCow && Array.isArray(freshCow.heat_graph_hourly)) {
                    hourlyRows = freshCow.heat_graph_hourly;
                    cowData.heat_graph_hourly = hourlyRows;
                  }
                }
                hSt.busy = false;
                hSt.statusHtml = '<div style="margin-bottom:8px;padding:7px 10px;border-radius:8px;font-size:12px;font-weight:700;background:#ecfdf5;color:#166534;border:1px solid #86efac;">✅ הגרף השעתי עודכן כעת מאפימילק!</div>';
                drawHourly();
                return;
              } else if (finalRun.status === 'stopped_by_user') {
                setHourlyStatus('⛔ הרובוט נעצר בגלל תזוזת עכבר/מקלדת בתחנה. נסה שוב כשהתחנה פנויה.', 'err');
              } else if (finalRun.status === 'skipped_busy') {
                setHourlyStatus('⏸️ רובוט אחר פעיל כרגע בתחנת הרפת — נסה שוב בעוד כדקה.', 'err');
              } else {
                setHourlyStatus('⚠️ לא התקבל גרף שעתי עדכני מאפימילק עבור פרה זו.', 'err');
              }
            } catch (err) {
              setHourlyStatus(`⚠️ ${esc(err && err.message ? err.message : 'שגיאה בהפעלת הרובוט')}`, 'err');
            } finally {
              hSt.busy = false;
              drawHourly();
            }
          });
        }
        if (hMeta) {
          bindHourlyInteraction(hourlyHost, pts, hMeta, null, drawHourly, false, pts, 0);
        }
      };
      drawHourly();
    };

    drawInline();
    renderHourlySection();
  }

  function buildMilkSeriesRows(cowData) {
    const map = new Map();
    ((cowData && cowData.noa_milk_history) || []).forEach((r) => {
      if (r.milk_kg != null || r.ecm_kg != null) map.set(r.milk_date, { ...r });
    });
    ((cowData && cowData.milk_reviews) || []).forEach((rv) => {
      const cur = map.get(rv.review_date);
      if (cur) {
        if (cur.fat_pct == null) cur.fat_pct = rv.fat_pct;
        if (cur.protein_pct == null) cur.protein_pct = rv.protein_pct;
        if (cur.scc == null) cur.scc = rv.scc;
      } else {
        map.set(rv.review_date, {
          milk_date: rv.review_date, lactation: rv.lactation, days_in_milk: rv.days_in_milk,
          milk_kg: rv.milk_kg, ecm_kg: rv.ecm_kg, fat_pct: rv.fat_pct, protein_pct: rv.protein_pct, scc: rv.scc,
        });
      }
    });
    return Array.from(map.values()).sort((a, b) => String(a.milk_date).localeCompare(String(b.milk_date)));
  }

  function buildMilkChartSvg(pts, chartEvents, reviews, bigMode, selectedBanner, evFilterState) {
    if (!pts.length) {
      return { html: '<div style="text-align:center;padding:20px;color:#52627A;font-size:12.5px;">אין נתוני חליבה בטווח זה.</div>', meta: null };
    }
    const minDate = pts[0].milk_date, maxDate = pts[pts.length - 1].milk_date;
    const visEvents = filterEventsByLayer(chartEvents, evFilterState).filter((ev) => ev.date >= minDate && ev.date <= maxDate);
    const showReviews = !evFilterState || evFilterState.MILK_REVIEW !== false;
    const visReviews = showReviews
      ? (reviews || []).filter((rv) => rv.review_date >= minDate && rv.review_date <= maxDate).sort((a, b) => a.review_date.localeCompare(b.review_date))
      : [];

    const milkVals = pts.map((p) => p.milk_kg != null ? Number(p.milk_kg) : null).filter((v) => v != null);
    const ecmVals = pts.map((p) => p.ecm_kg != null ? Number(p.ecm_kg) : null).filter((v) => v != null);
    const pctVals = [];
    pts.forEach((p) => { if (p.fat_pct != null) pctVals.push(Number(p.fat_pct)); if (p.protein_pct != null) pctVals.push(Number(p.protein_pct)); });
    visReviews.forEach((rv) => { if (rv.fat_pct != null) pctVals.push(Number(rv.fat_pct)); if (rv.protein_pct != null) pctVals.push(Number(rv.protein_pct)); });

    const maxKg = Math.max(...milkVals, ...ecmVals, 12) * 1.1;
    let pctMin = 2.0, pctMax = 6.5;
    if (pctVals.length) {
      pctMin = Math.max(0, Math.floor((Math.min(...pctVals) - 0.5) * 2) / 2);
      pctMax = Math.max(pctMin + 1.5, Math.ceil((Math.max(...pctVals) + 0.5) * 2) / 2);
    }

    const W = bigMode ? 760 : 590, H = bigMode ? 310 : 228;
    const padL = 38, padR = 40, padT = 38, padB = 24;
    const pW = W - padL - padR, pH = H - padT - padB;
    const xAt = (i) => pts.length === 1 ? padL + pW / 2 : padL + (i / (pts.length - 1)) * pW;
    const yKg = (v) => padT + pH - (Math.max(0, Number(v)) / maxKg) * pH;
    const yPct = (v) => padT + pH - ((Math.min(pctMax, Math.max(pctMin, Number(v))) - pctMin) / (pctMax - pctMin)) * pH;
    const buildSegs = (fn, ys) => {
      const segs = []; let cur = [];
      pts.forEach((p, i) => {
        const val = fn(p);
        if (val != null && !Number.isNaN(Number(val))) cur.push(`${xAt(i).toFixed(1)},${ys(val).toFixed(1)}`);
        else if (cur.length) { segs.push(cur); cur = []; }
      });
      if (cur.length) segs.push(cur);
      return segs;
    };

    const xAtDate = (dt) => {
      let bi = pts.findIndex((p) => p.milk_date >= dt);
      if (bi < 0) bi = pts.length - 1;
      return xAt(bi);
    };
    const evPins = buildEventPinsSvg(visEvents, xAtDate, padT, pH, 'data-bckm-ev', 4);

    const rvPins = visReviews.map((rv, idx) => {
      const rx = xAtDate(rv.review_date), rxStr = rx.toFixed(1);
      const fc = rv.fat_pct != null ? yPct(rv.fat_pct).toFixed(1) : null;
      const pc = rv.protein_pct != null ? yPct(rv.protein_pct).toFixed(1) : null;
      return `<g style="cursor:pointer" data-bckm-rv="${idx}">
        <line x1="${rxStr}" y1="${padT - 2}" x2="${rxStr}" y2="${padT + pH}" stroke="#2B4C7E" stroke-width="1.1" stroke-dasharray="2 2" opacity="0.5" style="pointer-events:none"/>
        ${fc ? `<circle cx="${rxStr}" cy="${fc}" r="3.5" fill="#d97706" stroke="#fff" stroke-width="1"/>` : ''}
        ${pc ? `<circle cx="${rxStr}" cy="${pc}" r="3.5" fill="#2B4C7E" stroke="#fff" stroke-width="1"/>` : ''}
        <rect x="${(rx - 7.5).toFixed(1)}" y="21" width="15" height="14" rx="4" fill="#2B4C7E" stroke="#d97706" stroke-width="1.1"/>
        <text x="${rxStr}" y="31" text-anchor="middle" font-size="8.5" font-weight="800" fill="#fff" style="pointer-events:none">ב</text>
      </g>`;
    }).join('');

    const midDt = pts.length > 2 ? pts[Math.floor(pts.length / 2)].milk_date : '';
    const hasAnyMilk = milkVals.length > 0 || ecmVals.length > 0;
    const html = `
      <div style="display:flex;gap:10px;flex-wrap:wrap;font-size:11.5px;margin-bottom:6px;align-items:center;">
        <strong style="color:#1d4ed8;">━━ חלב (ק״ג)</strong>
        <strong style="color:#8b4513;">━━ חמ״מ (ק״ג)</strong>
        <strong style="color:#d97706;">┅ שומן %</strong>
        <strong style="color:#2B4C7E;">┅ חלבון %</strong>
        <span style="color:#52627A;">אירועים: ${visEvents.length} · ביקורות: ${visReviews.length}</span>
        ${!hasAnyMilk ? '<span style="color:#b45309;font-weight:700;">· אין נתוני חליבה בטווח (ציר עד היום)</span>' : ''}
      </div>
      <div data-bck-milk-wrap="1">
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;background:#fff;border:1px solid #D6DFEA;border-radius:10px;display:block;">
          <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + pH}" stroke="#e2e8f0"/>
          <line x1="${W - padR}" y1="${padT}" x2="${W - padR}" y2="${padT + pH}" stroke="#e2e8f0"/>
          <line x1="${padL}" y1="${padT + pH}" x2="${W - padR}" y2="${padT + pH}" stroke="#cbd5e1"/>
          <text x="${padL - 4}" y="${padT + 8}" text-anchor="end" font-size="10" fill="#1d4ed8">${Math.round(maxKg)}</text>
          <text x="${padL - 4}" y="${padT + pH}" text-anchor="end" font-size="10" fill="#64748b">0</text>
          <text x="${W - padR + 4}" y="${padT + 8}" font-size="10" fill="#d97706">${pctMax.toFixed(1)}%</text>
          <text x="${W - padR + 4}" y="${padT + pH}" font-size="10" fill="#2B4C7E">${pctMin.toFixed(1)}%</text>
          ${buildSegs((p) => p.milk_kg, yKg).map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#1d4ed8" stroke-width="2.1"/>`).join('')}
          ${buildSegs((p) => p.ecm_kg, yKg).map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#8b4513" stroke-width="2.1"/>`).join('')}
          ${buildSegs((p) => p.fat_pct, yPct).map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#d97706" stroke-width="1.6" stroke-dasharray="4 2"/>`).join('')}
          ${buildSegs((p) => p.protein_pct, yPct).map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#2B4C7E" stroke-width="1.6" stroke-dasharray="3 2"/>`).join('')}
          ${!hasAnyMilk ? `<text x="${(padL + pW / 2).toFixed(1)}" y="${(padT + pH / 2).toFixed(1)}" text-anchor="middle" font-size="11.5" fill="#94a3b8">אין נתוני חליבה בטווח זה</text>` : ''}
          ${evPins}
          ${rvPins}
          <text x="${padL}" y="${H - 5}" font-size="10" fill="#64748b">${esc(fmtDateIl(minDate))}</text>
          ${midDt ? `<text x="${padL + pW / 2}" y="${H - 5}" text-anchor="middle" font-size="10" fill="#64748b">${esc(fmtDateIl(midDt))}</text>` : ''}
          <text x="${W - padR}" y="${H - 5}" text-anchor="end" font-size="10" fill="#64748b">${esc(fmtDateIl(maxDate))}</text>
        </svg>
      </div>
      ${selectedBanner ? `<div class="bck-ev-banner">${selectedBanner}</div>` : (!bigMode ? '<div style="font-size:11px;color:#64748b;margin-top:5px;">💡 העבר סמן לערכים מדויקים, לחץ על סימן אירוע לפרטים, או לחץ על הגרף להגדלה וזום.</div>' : '')}
    `;
    return { html, meta: { W, padL, padR, padT, pH, xAt, yKg, yPct, visEvents, visReviews } };
  }

  function renderMilkSection(opts) {
    injectCssOnce();
    const host = typeof opts.containerId === 'string' ? document.getElementById(opts.containerId) : opts.containerId;
    if (!host || !opts.cowData) return;
    const cowData = opts.cowData;
    const c = cowData.cow || {};
    const s = c.snapshot || {};
    const farmTag = c.farm_tag || '';
    const allRows = buildMilkSeriesRows(cowData);
    const lacSummary = cowData.lactation_milk_summary || [];
    const chartEvents = cowData.chart_events || [];
    const reviews = cowData.milk_reviews || [];
    const hasMilkData = allRows.length > 0
      || reviews.length > 0
      || lacSummary.length > 0
      || Number(s.lactation || 0) > 0
      || (c.last_daily_yield != null && Number(c.last_daily_yield) > 0);
    if (!hasMilkData) {
      host.innerHTML = '';
      host.style.display = 'none';
      return { openZoomModal: () => {}, redraw: () => {} };
    }
    host.style.display = '';
    const latestLacStr = lacSummary.length ? String(lacSummary[0].lactation) : 'ALL';

    const st = {
      range: opts.defaultRange || 'LAC',
      view: 'chart',
      selectedLac: lacSummary.length ? String(lacSummary[0].lactation) : 'ALL',
      zoomStart: null,
      zoomEnd: null,
      touchBrush: false,
      selectedBanner: '',
      evFilter: createEventFilterState({ includeReviews: true }),
    };

    const getBase = () => {
      let base = allRows;
      if (st.selectedLac !== 'ALL') {
        const byLac = allRows.filter((p) => String(p.lactation ?? '') === String(st.selectedLac));
        if (byLac.length) base = byLac;
      }
      const isLatestOrAll = !allRows.length || st.selectedLac === 'ALL' || st.selectedLac === latestLacStr;
      if (isLatestOrAll) {
        const spanMin = st.range === 'LAC' ? 30 : (Number(st.range) || 30);
        base = extendDailyRowsToToday(
          base,
          'milk_date',
          (d) => ({ milk_date: d, lactation: st.selectedLac !== 'ALL' ? st.selectedLac : null, milk_kg: null, ecm_kg: null, fat_pct: null, protein_pct: null, scc: null, _isGap: true }),
          spanMin,
        );
      }
      return st.range === 'LAC' ? base : base.slice(-Number(st.range));
    };

    const getPts = () => {
      const base = getBase();
      if (st.zoomStart && st.zoomEnd) {
        const z = base.filter((p) => p.milk_date >= st.zoomStart && p.milk_date <= st.zoomEnd);
        if (z.length >= 2) return z;
      }
      return base;
    };

    const printActiveMilkView = (scopeEl) => {
      const s = c.snapshot || {};
      const lacLbl = st.selectedLac === 'ALL' ? 'כל התחלובות' : `תחלובה ${st.selectedLac}`;
      const rangeLbl = st.range === 'LAC' ? 'כל הטווח' : `${st.range} ימים אחרונים`;
      const title = `עקומת תחלובה, חלב ומוצקים — פרה #${farmTag || '—'}`;
      const subtitle = `${lacLbl} · ${rangeLbl}${c.current_group ? ` · קבוצה: ${c.current_group}` : ''}`;
      const kpiHtml = `
        <div class="bpk-kpis">
          <div class="bpk-kpi"><div class="lbl">פרה / ממשלתי</div><div class="val">#${esc(farmTag || '—')} (${esc(c.gov_id || '—')})</div></div>
          <div class="bpk-kpi"><div class="lbl">תחלובה / ימי חליבה</div><div class="val">${esc(s.lactation ?? '—')} / ${esc(s.days_in_milk ?? '—')}</div></div>
          <div class="bpk-kpi"><div class="lbl">חלב אחרון / חמ״מ</div><div class="val">${fmtNum(c.last_daily_yield, 1)} / ${fmtNum(c.weekly_ecm, 1)}</div></div>
          <div class="bpk-kpi"><div class="lbl">רת״ס אחרון</div><div class="val">${esc(s.last_scc ?? '—')}</div></div>
        </div>
      `;
      let contentHtml = '';
      const tblEl = scopeEl && scopeEl.querySelector('table');
      if (st.view === 'table' && tblEl && global.BakaiPrintKit) {
        contentHtml = kpiHtml + global.BakaiPrintKit.sanitizeTableHtml(tblEl, { hideActionColumns: false });
      } else {
        const svgEl = scopeEl && scopeEl.querySelector('svg');
        const svgHtml = svgEl ? svgEl.outerHTML : '<div style="padding:16px;color:#52627A;">אין נתונים לגרף בטווח זה.</div>';
        contentHtml = kpiHtml +
          `<div class="bpk-chart-legend">
            <span style="color:#1d4ed8;">━━ חלב (ק״ג)</span>
            <span style="color:#8b4513;">━━ חמ״מ (ק״ג)</span>
            <span style="color:#d97706;">┅ שומן %</span>
            <span style="color:#2B4C7E;">┅ חלבון %</span>
          </div>` +
          svgHtml;
      }
      if (global.BakaiPrintKit) {
        global.BakaiPrintKit.printHtml({ title, subtitle, bodyHtml: contentHtml, landscape: true });
      } else {
        window.print();
      }
    };

    const bindMilkHover = (scope, pts, meta, readoutEl, redrawFn, isModal, basePts) => {
      if (!meta) return;
      bindEventPinClicks(scope, 'data-bckm-ev', meta.visEvents, (banner) => {
        st.selectedBanner = banner;
        redrawFn();
      });
      scope.querySelectorAll('[data-bckm-rv]').forEach((g) => {
        g.addEventListener('click', (ev) => {
          ev.stopPropagation();
          const rv = meta.visReviews[Number(g.getAttribute('data-bckm-rv'))];
          if (rv) {
            st.selectedBanner = `<strong>🧪 ביקורת חלב ${esc(fmtDateIl(rv.review_date))}:</strong> חלב ${fmtNum(rv.milk_kg, 1)} · חמ״מ ${fmtNum(rv.ecm_kg, 1)} · שומן ${rv.fat_pct != null ? fmtNum(rv.fat_pct, 2) + '%' : '—'} · חלבון ${rv.protein_pct != null ? fmtNum(rv.protein_pct, 2) + '%' : '—'}${rv.scc != null ? ' · רת״ס ' + esc(rv.scc) : ''}`;
            redrawFn();
          }
        });
      });

      const wrap = scope.querySelector('[data-bck-milk-wrap]');
      if (!wrap) return;
      attachInteractiveChart({
        wrapEl: wrap,
        points: pts,
        xAtIdx: meta.xAt,
        padL: meta.padL, padR: meta.padR, padT: meta.padT, pH: meta.pH, W: meta.W,
        isModal,
        touchBrush: st.touchBrush,
        readoutEl,
        ignoreSelector: '[data-bckm-ev],[data-bckm-rv]',
        getMarkers: (pt) => [
          pt.milk_kg != null ? { y: meta.yKg(pt.milk_kg), color: '#1d4ed8' } : null,
          pt.ecm_kg != null ? { y: meta.yKg(pt.ecm_kg), color: '#8b4513' } : null,
          pt.fat_pct != null ? { y: meta.yPct(pt.fat_pct), color: '#d97706' } : null,
          pt.protein_pct != null ? { y: meta.yPct(pt.protein_pct), color: '#2B4C7E' } : null,
        ],
        formatTooltipHtml: (pt) => `
          <div style="font-weight:900;border-bottom:1px solid rgba(255,255,255,0.18);padding-bottom:3px;margin-bottom:3px;">📅 ${esc(fmtDateIl(pt.milk_date))}${pt.days_in_milk != null ? ` (${esc(pt.days_in_milk)} ימ״ח)` : ''}</div>
          <div>חלב: <strong style="color:#93c5fd;">${fmtNum(pt.milk_kg, 1)} ק״ג</strong> · חמ״מ: <strong style="color:#fdba74;">${fmtNum(pt.ecm_kg, 1)}</strong></div>
          ${pt.fat_pct != null || pt.protein_pct != null ? `<div>שומן: <strong style="color:#fcd34d;">${pt.fat_pct != null ? fmtNum(pt.fat_pct, 2) + '%' : '—'}</strong> · חלבון: <strong style="color:#cbd5e1;">${pt.protein_pct != null ? fmtNum(pt.protein_pct, 2) + '%' : '—'}</strong></div>` : ''}
        `,
        formatReadoutHtml: (pt) => `
          <span>📅 <strong>${esc(fmtDateIl(pt.milk_date))}</strong>${pt.days_in_milk != null ? ` · ימ״ח ${esc(pt.days_in_milk)}` : ''}</span>
          <span>חלב: <strong style="color:#1d4ed8;">${fmtNum(pt.milk_kg, 1)}</strong></span>
          <span>חמ״מ: <strong style="color:#8b4513;">${fmtNum(pt.ecm_kg, 1)}</strong></span>
          <span>שומן: <strong style="color:#d97706;">${pt.fat_pct != null ? fmtNum(pt.fat_pct, 2) + '%' : '—'}</strong></span>
          <span>חלבון: <strong style="color:#2B4C7E;">${pt.protein_pct != null ? fmtNum(pt.protein_pct, 2) + '%' : '—'}</strong></span>
        `,
        onOpenZoom: openZoomModal,
        onDragZoom: isModal ? (i1, i2) => {
          if (i2 > i1 && pts[i1] && pts[i2]) {
            st.zoomStart = pts[i1].milk_date;
            st.zoomEnd = pts[i2].milk_date;
            redrawFn();
          }
        } : null,
        onWheelZoom: isModal ? (factor, ratio) => {
          if (!basePts || basePts.length < 5) return;
          let i1 = st.zoomStart ? basePts.findIndex((p) => p.milk_date >= st.zoomStart) : 0;
          let i2 = st.zoomEnd ? basePts.findIndex((p) => p.milk_date >= st.zoomEnd) : basePts.length - 1;
          if (i1 < 0) i1 = 0; if (i2 < 0) i2 = basePts.length - 1;
          const span = i2 - i1;
          if (factor < 1 && span <= 4) return;
          let ns = Math.round(span * factor);
          if (factor < 1 && ns >= span) ns = Math.max(4, span - 2);
          if (factor > 1 && ns <= span) ns = span + 2;
          if (ns >= basePts.length - 1) { st.zoomStart = null; st.zoomEnd = null; redrawFn(); return; }
          ns = Math.max(4, Math.min(basePts.length - 1, ns));
          const anchor = i1 + span * Math.max(0, Math.min(1, ratio));
          const n1 = Math.max(0, Math.min(basePts.length - 1 - ns, Math.round(anchor - ns * ratio)));
          st.zoomStart = basePts[n1].milk_date;
          st.zoomEnd = basePts[n1 + ns].milk_date;
          redrawFn();
        } : null,
      });
    };

    const openZoomModal = () => {
      const bg = ensureZoomModal();
      const title = bg.querySelector('#bckZoomTitle');
      const body = bg.querySelector('#bckZoomBody');
      title.textContent = `📈 עקומת תנובה ומוצקים מוגדלת · פרה #${farmTag}`;

      const drawZoom = () => {
        const basePts = getBase();
        const pts = getPts();
        const built = buildMilkChartSvg(pts, chartEvents, reviews, true, st.selectedBanner, st.evFilter);
        const realPts = pts.filter((p) => !p._isGap);
        const lastPt = realPts.length ? realPts[realPts.length - 1] : null;
        const lacOpts = '<option value="ALL">כל התחלובות</option>' + lacSummary.map((l) => `<option value="${esc(l.lactation)}" ${String(l.lactation) === st.selectedLac ? 'selected' : ''}>תחלובה ${esc(l.lactation)}</option>`).join('');
        body.innerHTML = `
          ${renderAfimilkLactationKpiHtml(cowData)}
          <div class="bck-toolbar">
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              ${['10', '30', '90', 'LAC'].map((rk) => `<button type="button" class="bck-btn ${st.range === rk ? 'active' : ''}" data-bckm-r="${rk}">${rk === 'LAC' ? 'תחלובה' : rk + 'י׳'}</button>`).join('')}
              <select class="bck-btn" id="bckmZmLac">${lacOpts}</select>
            </div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              <button type="button" class="bck-btn" id="bckmZIn">➕ זום</button>
              <button type="button" class="bck-btn" id="bckmZOut">➖ התרחק</button>
              <button type="button" class="bck-btn" id="bckmPanL">◀</button>
              <button type="button" class="bck-btn" id="bckmPanR">▶</button>
              <button type="button" class="bck-btn ${st.touchBrush ? 'active' : ''}" id="bckmTouchBrush" title="בנייד: גרור אצבע לבחירת חלק מהטווח">✂️ בחר טווח</button>
              <button type="button" class="bck-btn" id="bckmZmPrintBtn">🖨️ הדפס</button>
              ${st.zoomStart ? '<button type="button" class="bck-btn" id="bckmZReset">↺ איפוס</button>' : ''}
            </div>
          </div>
          ${renderEventCheckboxesHtml(st.evFilter, chartEvents, { includeReviews: true, reviewCount: reviews.length })}
          ${built.html}
          <div class="bck-readout" id="bckmZmReadout">
            ${lastPt
              ? `<span>${st.touchBrush ? 'גרור על הגרף לבחירת טווח · ' : 'הזז סמן או גרור טווח לזום · '}אחרון ${esc(fmtDateIl(lastPt.milk_date))}: חלב <strong>${fmtNum(lastPt.milk_kg, 1)}</strong> · חמ״מ <strong>${fmtNum(lastPt.ecm_kg, 1)}</strong></span>`
              : 'אין נתוני חליבה בטווח זה'}
          </div>
        `;
        body.querySelectorAll('[data-bckm-r]').forEach((b) => b.addEventListener('click', () => {
          st.range = b.getAttribute('data-bckm-r'); st.zoomStart = null; st.zoomEnd = null; drawZoom(); drawInline();
        }));
        body.querySelector('#bckmZmLac')?.addEventListener('change', (e) => {
          st.selectedLac = e.target.value; st.zoomStart = null; st.zoomEnd = null; drawZoom(); drawInline();
        });
        bindEventCheckboxHandlers(body, st.evFilter, () => { drawZoom(); drawInline(); });
        body.querySelector('#bckmTouchBrush')?.addEventListener('click', () => {
          st.touchBrush = !st.touchBrush; drawZoom();
        });
        const zoomSpan = (factor) => {
          if (!basePts.length) return;
          let i1 = st.zoomStart ? basePts.findIndex((p) => p.milk_date >= st.zoomStart) : 0;
          let i2 = st.zoomEnd ? basePts.findIndex((p) => p.milk_date >= st.zoomEnd) : basePts.length - 1;
          if (i1 < 0) i1 = 0; if (i2 < 0) i2 = basePts.length - 1;
          const span = i2 - i1;
          if (factor < 1 && span <= 4) return;
          const ns = Math.round(span * factor);
          if (ns >= basePts.length - 1) { st.zoomStart = null; st.zoomEnd = null; drawZoom(); return; }
          const clamped = Math.max(4, Math.min(basePts.length - 1, ns));
          const mid = Math.round((i1 + i2) / 2);
          const n1 = Math.max(0, Math.min(basePts.length - 1 - clamped, Math.round(mid - clamped / 2)));
          st.zoomStart = basePts[n1].milk_date;
          st.zoomEnd = basePts[n1 + clamped].milk_date;
          drawZoom();
        };
        const pan = (dir) => {
          if (!st.zoomStart || !basePts.length) return;
          let i1 = basePts.findIndex((p) => p.milk_date >= st.zoomStart);
          let i2 = basePts.findIndex((p) => p.milk_date >= st.zoomEnd);
          if (i1 < 0) i1 = 0; if (i2 < 0) i2 = basePts.length - 1;
          const span = Math.max(3, i2 - i1);
          const step = Math.max(1, Math.round(span * 0.35)) * dir;
          const n1 = Math.max(0, Math.min(basePts.length - 1 - span, i1 + step));
          st.zoomStart = basePts[n1].milk_date;
          st.zoomEnd = basePts[Math.min(basePts.length - 1, n1 + span)].milk_date;
          drawZoom();
        };
        body.querySelector('#bckmZIn')?.addEventListener('click', () => zoomSpan(0.65));
        body.querySelector('#bckmZOut')?.addEventListener('click', () => zoomSpan(1.5));
        body.querySelector('#bckmPanL')?.addEventListener('click', () => pan(-1));
        body.querySelector('#bckmPanR')?.addEventListener('click', () => pan(1));
        body.querySelector('#bckmZmPrintBtn')?.addEventListener('click', () => printActiveMilkView(body));
        body.querySelector('#bckmZReset')?.addEventListener('click', () => { st.zoomStart = null; st.zoomEnd = null; drawZoom(); });
        bindMilkHover(body, pts, built.meta, body.querySelector('#bckmZmReadout'), drawZoom, true, basePts);
      };
      drawZoom();
      bg.classList.add('open');
    };

    const drawInline = () => {
      const pts = getBase();
      const lacOpts = '<option value="ALL">כל התחלובות</option>' + lacSummary.map((l) => `<option value="${esc(l.lactation)}" ${String(l.lactation) === st.selectedLac ? 'selected' : ''}>תחלובה ${esc(l.lactation)}</option>`).join('');
      let bodyHtml = '';
      let chartMeta = null;
      if (st.view === 'table') {
        const revRows = pts.filter((r) => !r._isGap).reverse().slice(0, 150);
        bodyHtml = revRows.length ? `
          <div style="max-height:260px;overflow:auto;border:1px solid #e2e8f0;border-radius:8px;">
            <table style="width:100%;border-collapse:collapse;font-size:12px;">
              <thead><tr><th>תאריך</th><th>תח׳</th><th>ימ״ח</th><th style="color:#1d4ed8">חלב</th><th style="color:#8b4513">חמ״מ</th><th>שומן%</th><th>חלבון%</th><th>רת״ס</th></tr></thead>
              <tbody>${revRows.map((r) => `<tr>
                <td>${esc(fmtDateIl(r.milk_date))}</td><td>${esc(r.lactation ?? '—')}</td><td>${esc(r.days_in_milk ?? '—')}</td>
                <td style="color:#1d4ed8;font-weight:700;">${fmtNum(r.milk_kg, 1)}</td>
                <td style="color:#8b4513;font-weight:700;">${fmtNum(r.ecm_kg, 1)}${r.ecm_is_extrapolated ? '*' : ''}</td>
                <td>${r.fat_pct != null ? fmtNum(r.fat_pct, 2) + '%' : '—'}</td>
                <td>${r.protein_pct != null ? fmtNum(r.protein_pct, 2) + '%' : '—'}</td>
                <td>${esc(r.scc ?? '—')}</td>
              </tr>`).join('')}</tbody>
            </table>
          </div>` : '<div style="padding:16px;text-align:center;color:#52627A;">אין נתוני חליבה בטווח זה.</div>';
      } else {
        const built = buildMilkChartSvg(pts, chartEvents, reviews, false, st.selectedBanner, st.evFilter);
        bodyHtml = renderEventCheckboxesHtml(st.evFilter, chartEvents, { includeReviews: true, reviewCount: reviews.length }) + built.html;
        chartMeta = built.meta;
      }

      host.innerHTML = `
        ${renderAfimilkLactationKpiHtml(cowData)}
        <div class="bck-toolbar">
          <strong style="font-size:14px;color:#1B365D;">📈 עקומת תנובה, חמ״מ ומוצקים</strong>
          <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
            ${['10', '30', '90', 'LAC'].map((rk) => `<button type="button" class="bck-btn ${st.range === rk ? 'active' : ''}" data-bckm-ir="${rk}">${rk === 'LAC' ? 'תחלובה' : rk + 'י׳'}</button>`).join('')}
            <select class="bck-btn" id="bckmLac">${lacOpts}</select>
            <button type="button" class="bck-btn ${st.view === 'chart' ? 'active' : ''}" data-bckm-iv="chart">גרף</button>
            <button type="button" class="bck-btn ${st.view === 'table' ? 'active' : ''}" data-bckm-iv="table">טבלה</button>
            <button type="button" class="bck-btn" id="bckmOpenZoom">🔍 הגדל</button>
            <button type="button" class="bck-btn" id="bckmPrintBtn">🖨️ הדפס</button>
            ${opts.drillUrl ? `<a class="bck-btn" style="text-decoration:none;" href="${esc(opts.drillUrl)}" target="_blank" rel="noopener">🔗 דף מלא</a>` : ''}
          </div>
        </div>
        ${bodyHtml}
      `;
      host.querySelectorAll('[data-bckm-ir]').forEach((b) => b.addEventListener('click', () => {
        st.range = b.getAttribute('data-bckm-ir'); st.zoomStart = null; st.zoomEnd = null; drawInline();
      }));
      host.querySelector('#bckmLac')?.addEventListener('change', (e) => {
        st.selectedLac = e.target.value; st.zoomStart = null; st.zoomEnd = null; drawInline();
      });
      host.querySelectorAll('[data-bckm-iv]').forEach((b) => b.addEventListener('click', () => {
        st.view = b.getAttribute('data-bckm-iv'); drawInline();
      }));
      bindEventCheckboxHandlers(host, st.evFilter, drawInline);
      host.querySelector('#bckmOpenZoom')?.addEventListener('click', openZoomModal);
      host.querySelector('#bckmPrintBtn')?.addEventListener('click', () => printActiveMilkView(host));
      if (chartMeta) bindMilkHover(host, pts, chartMeta, null, drawInline, false, pts);
    };

    drawInline();
    const api = { openZoomModal, redraw: drawInline };
    return api;
  }

  function openMilkZoomModalForData(cowData, initOpts = {}) {
    const tmpHost = document.createElement('div');
    const ctrl = renderMilkSection({ containerId: tmpHost, cowData, ...initOpts });
    if (ctrl && ctrl.openZoomModal) ctrl.openZoomModal();
  }

  global.BakaiChartKit = {
    todayIl,
    addDaysIso,
    extendDailyRowsToToday,
    EVENT_LAYER_GROUPS,
    createEventFilterState,
    filterEventsByLayer,
    renderEventCheckboxesHtml,
    bindEventCheckboxHandlers,
    buildEventPinsSvg,
    bindEventPinClicks,
    renderAfimilkLactationKpiHtml,
    renderCowHeroHtml,
    attachInteractiveChart,
    ensureZoomModal,
    createSliceState,
    applyRange,
    getZoomedSlice,
    zoomSliceBy,
    panSliceBy,
    renderMilkSection,
    openMilkZoomModalForData,
    renderRuminationSection,
  };
})(window);
