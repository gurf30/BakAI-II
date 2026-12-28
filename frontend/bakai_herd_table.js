/**
 * BakAI-II Shared Full Herd Table (Sortable + Per-Column Excel-Style Filters).
 * Used identically in Main Portal (#ptab-herd) and Cow Card App (/app/cowcard/).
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

  function formatCowAge(ageDays) {
    if (ageDays === null || ageDays === undefined || Number.isNaN(Number(ageDays))) {
      return { text: '—', sort: '', months: null, title: '' };
    }
    const d = Math.max(0, Math.round(Number(ageDays)));
    const months = Number((d / 30.4375).toFixed(1));
    if (d < 60) return { text: `${d} י׳`, sort: String(d), months, title: `${d} ימים` };
    if (d < 365) {
      const m = Math.max(2, Math.round(d / 30.4375));
      return { text: `${m} ח׳`, sort: String(d), months, title: `${months} חודשים` };
    }
    const y = (d / 365.25).toFixed(1);
    return { text: `${y} ש׳`, sort: String(d), months, title: `${y} שנים (${months} חוד׳)` };
  }

  function formatShortGroup(grp) {
    const s = String(grp || '').trim().replace(/\s+/g, ' ');
    if (!s) return '—';
    const mm = s.match(/^חולבות\s*(\d+)$/);
    if (mm) return `ח${mm[1]}`;
    const map = {
      'חולבות': 'חול׳',
      'יבשות': 'יב׳',
      'עגלות הרות': 'עג.הר',
      'לול ישן': 'לול',
      'פיטום': 'פיט׳',
      'יונקים': 'יונק׳',
      'יונקים - ישן': 'יונק.י',
      'EXITED': 'יצאה',
    };
    return map[s] || s;
  }

  function getAgeMonths(a) {
    if (a.age_months != null && !Number.isNaN(Number(a.age_months))) return Number(Number(a.age_months).toFixed(1));
    if (a.age_days != null && !Number.isNaN(Number(a.age_days))) return Number((Number(a.age_days) / 30.4375).toFixed(1));
    return null;
  }

  function getReproInfo(a) {
    const preg = a.days_pregnant != null ? Number(a.days_pregnant) : 0;
    const insem = a.days_since_insemination != null ? Number(a.days_since_insemination) : 0;
    if (preg > 0) return { status: 'preg', statusLabel: 'הרה', days: preg, sort: String(preg), html: `<span class="badge badge-mint">${preg} הרה✓</span>` };
    if (insem > 0) return { status: 'insem', statusLabel: 'לאחר הזרעה', days: insem, sort: String(insem), html: `<span>${insem}</span>` };
    return { status: 'open', statusLabel: 'ללא הזרעה', days: null, sort: '', html: '—' };
  }

  function injectStylesOnce() {
    if (document.getElementById('bakaiHerdTableCss')) return;
    const style = document.createElement('style');
    style.id = 'bakaiHerdTableCss';
    style.textContent = `
      .bht-wrap { width: 100%; }
      .bht-toolbar {
        padding: 10px 14px; display: flex; flex-wrap: wrap; align-items: center;
        justify-content: space-between; gap: 8px; border-bottom: 1px solid var(--border, #D6DFEA);
        background: #fcfdff;
      }
      .bht-pills { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
      .bht-pill {
        background: var(--surface, #fff); color: var(--muted, #52627A);
        border: 1px solid var(--border, #D6DFEA); border-radius: 999px;
        padding: 5px 11px; font-size: 12px; font-weight: 700; cursor: pointer;
      }
      .bht-pill.active { background: #EFF4FA; color: #1B365D; border-color: #93B4D8; }
      .bht-search { padding: 7px 11px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 13px; min-width: 210px; }
      .bht-active-bar {
        display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 7px 14px;
        background: #F4F7FC; border-bottom: 1px solid var(--border, #D6DFEA); font-size: 12px;
      }
      .bht-chip {
        display: inline-flex; align-items: center; gap: 5px; background: #fff;
        color: #1B365D; border: 1px solid #B6C7DE; border-radius: 999px;
        padding: 2px 9px; font-size: 11.5px; font-weight: 700;
      }
      .bht-chip button { background: none; border: none; color: #b91c1c; font-weight: 800; cursor: pointer; padding: 0; font-size: 13px; }
      .bht-reset-btn {
        background: #fee2e2; color: #b91c1c; border: 1px solid #fecaca; border-radius: 999px;
        padding: 3px 10px; font-size: 11.5px; font-weight: 800; cursor: pointer;
      }
      .bht-scroll { width: 100%; overflow-x: auto; max-height: 72vh; }
      .bht-table { width: 100%; border-collapse: collapse; font-size: 12.5px; text-align: right; }
      .bht-table th, .bht-table td { padding: 5px 5px; border-bottom: 1px solid var(--border, #D6DFEA); white-space: nowrap; }
      .bht-table td.wrap { white-space: normal; }
      .bht-table td { font-variant-numeric: tabular-nums; }
      .bht-table td .badge { white-space: nowrap; }
      .bht-cell-clip { max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block; vertical-align: middle; }
      .bht-table thead th {
        position: sticky; top: 0; z-index: 5; background: #EFF4FA; color: #1B365D;
        font-weight: 800; font-size: 11.5px; line-height: 1.2; vertical-align: middle;
        user-select: none; white-space: normal;
      }
      .bht-th-inner { display: inline-flex; align-items: center; justify-content: center; gap: 4px; width: 100%; }
      .bht-th-lbl { cursor: pointer; display: inline-flex; align-items: center; gap: 2px; }
      .bht-th-lbl:hover { text-decoration: underline; }
      .bht-flt-btn {
        border: 1px solid transparent; background: transparent; color: #64748b;
        border-radius: 5px; padding: 1px 4px; font-size: 10px; line-height: 1;
        cursor: pointer; flex-shrink: 0;
      }
      .bht-flt-btn:hover { background: #DBE6F5; color: #1B365D; }
      .bht-flt-btn.active { background: #2563EB; color: #fff; border-color: #1D4ED8; }
      .bht-table tbody tr { cursor: pointer; }
      .bht-table tbody tr:hover { background: #F8FAFD; }
      .bht-popover-bg {
        position: fixed; inset: 0; z-index: 1200; background: rgba(15,23,42,0.18);
      }
      .bht-popover {
        position: fixed; z-index: 1201; width: min(305px, calc(100vw - 20px));
        background: #fff; border: 1.5px solid #93B4D8; border-radius: 12px;
        box-shadow: 0 14px 36px rgba(15,23,42,0.22); padding: 10px 12px;
        direction: rtl; color: #111C2D; font-size: 12.5px;
      }
      .bht-pop-hdr { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-weight: 800; color: #1B365D; }
      .bht-pop-sort { display: flex; gap: 6px; margin-bottom: 8px; }
      .bht-pop-sort button { flex: 1; border: 1px solid #cbd5e1; background: #f8fafc; border-radius: 7px; padding: 4px 6px; font-size: 11px; font-weight: 700; cursor: pointer; }
      .bht-pop-sort button.active { background: #1B365D; color: #fff; border-color: #1B365D; }
      .bht-range-row { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-bottom: 8px; }
      .bht-range-row input { width: 100%; padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 7px; font-size: 12.5px; }
      .bht-val-search { width: 100%; padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 7px; font-size: 12px; margin-bottom: 6px; }
      .bht-val-actions { display: flex; justify-content: space-between; font-size: 11.5px; margin-bottom: 4px; color: #2563EB; font-weight: 700; }
      .bht-val-actions button { background: none; border: none; color: inherit; cursor: pointer; font-weight: 700; padding: 0; font-size: 11.5px; }
      .bht-val-list { max-height: 175px; overflow-y: auto; border: 1px solid #e2e8f0; border-radius: 8px; padding: 4px; background: #fafcff; margin-bottom: 8px; }
      .bht-val-item { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 4px 6px; border-radius: 6px; cursor: pointer; font-size: 12px; }
      .bht-val-item:hover { background: #EFF4FA; }
      .bht-val-item label { display: flex; align-items: center; gap: 6px; cursor: pointer; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .bht-val-cnt { font-size: 11px; color: #64748b; }
      .bht-pop-foot { display: flex; gap: 6px; }
      .bht-pop-foot button { flex: 1; padding: 7px 10px; border-radius: 8px; font-weight: 800; font-size: 12.5px; cursor: pointer; border: 1px solid #cbd5e1; }
      .bht-btn-apply { background: #1B365D; color: #fff; border-color: #1B365D !important; }
      .bht-btn-clear { background: #fff; color: #b91c1c; }
    `;
    document.head.appendChild(style);
  }

  const COLUMNS = [
    { key: '_idx', label: '#', filterable: false, sortable: false, align: 'center' },
    {
      key: 'farm_tag', label: 'פרה', kind: 'num_values', rangeLabel: 'טווח מספרי פרה',
      getVal: (a) => /^\d+$/.test(String(a.farm_tag || '')) ? Number(a.farm_tag) : String(a.farm_tag || ''),
      getValKey: (a) => String(a.farm_tag || '').trim(),
      getValLabel: (a) => String(a.farm_tag || '—'),
      getSort: (a) => /^\d+$/.test(String(a.farm_tag || '')) ? Number(a.farm_tag) : String(a.farm_tag || ''),
    },
    {
      key: 'current_group', label: 'קב.', kind: 'category',
      getValKey: (a) => (a.current_group || '').trim() || '__EMPTY__',
      getValLabel: (a) => {
        const raw = (a.current_group || '').trim();
        if (!raw) return 'ללא קבוצה';
        const sh = formatShortGroup(raw);
        return sh !== raw ? `${sh} (${raw})` : raw;
      },
      getSort: (a) => (a.current_group || '').trim(),
    },
    {
      key: 'age_months', label: 'גיל', kind: 'num_values', rangeLabel: 'גיל בחודשים (מ־ / עד)',
      getVal: (a) => getAgeMonths(a),
      getValKey: (a) => { const m = getAgeMonths(a); return m == null ? '__EMPTY__' : String(Math.round(m)); },
      getValLabel: (a) => { const m = getAgeMonths(a); return m == null ? '(ללא)' : `${Math.round(m)} חוד׳`; },
      getSort: (a) => a.age_days != null ? Number(a.age_days) : null,
    },
    {
      key: 'lactation', label: 'מס׳<br>תח.', title: 'מספר תחלובה', kind: 'num_values', rangeLabel: 'תחלובה (מ־ / עד)',
      getVal: (a) => a.lactation != null ? Number(a.lactation) : null,
      getValKey: (a) => a.lactation != null ? String(a.lactation) : '__EMPTY__',
      getValLabel: (a) => a.lactation != null ? (Number(a.lactation) === 0 ? '0 (עגלה)' : String(a.lactation)) : '(ללא)',
      getSort: (a) => a.lactation != null ? Number(a.lactation) : null,
    },
    {
      key: 'days_in_milk', label: 'ימים<br>בתח.', title: 'ימים בתחלובה', kind: 'num_values', rangeLabel: 'ימים (מ־ / עד)',
      getVal: (a) => a.days_in_milk != null ? Number(a.days_in_milk) : null,
      getValKey: (a) => a.days_in_milk != null ? String(a.days_in_milk) : '__EMPTY__',
      getValLabel: (a) => a.days_in_milk != null ? String(a.days_in_milk) : '(ללא)',
      getSort: (a) => a.days_in_milk != null ? Number(a.days_in_milk) : null,
    },
    {
      key: 'repro', label: 'ימים מהז.<br>/ הריון', title: 'ימים מהזרעה / הריון', kind: 'repro', rangeLabel: 'ימים (מ־ / עד)',
      getSort: (a) => { const r = getReproInfo(a); return r.days; },
    },
    {
      key: 'last_insemination_no', label: 'מס׳<br>הז.', title: 'מספר הזרעה', kind: 'num_values', rangeLabel: 'מספר הזרעה (מ־ / עד)',
      getVal: (a) => (a.last_insemination_no != null && Number(a.last_insemination_no) > 0) ? Number(a.last_insemination_no) : 0,
      getValKey: (a) => (a.last_insemination_no != null && Number(a.last_insemination_no) > 0) ? String(a.last_insemination_no) : '0',
      getValLabel: (a) => (a.last_insemination_no != null && Number(a.last_insemination_no) > 0) ? String(a.last_insemination_no) : '0 (ללא)',
      getSort: (a) => (a.last_insemination_no != null && Number(a.last_insemination_no) > 0) ? Number(a.last_insemination_no) : 0,
    },
    {
      key: 'weekly_avg_milk', label: 'חלב יומי<br>(ממ׳ שבוע)', title: 'חלב יומי ממוצע', kind: 'num_values', rangeLabel: 'ק"ג חלב (מ־ / עד)',
      getVal: (a) => a.weekly_avg_milk != null ? Number(a.weekly_avg_milk) : null,
      getValKey: (a) => a.weekly_avg_milk != null ? String(Math.round(Number(a.weekly_avg_milk))) : '__EMPTY__',
      getValLabel: (a) => a.weekly_avg_milk != null ? `${Math.round(Number(a.weekly_avg_milk))} ליטר` : '(ללא)',
      getSort: (a) => a.weekly_avg_milk != null ? Number(a.weekly_avg_milk) : null,
    },
    {
      key: 'weekly_ecm', label: 'חמ"מ יומי<br>(ממ׳ שבוע)', title: 'חמ"מ יומי', kind: 'num_values', rangeLabel: 'חמ"מ (מ־ / עד)',
      getVal: (a) => a.weekly_ecm != null ? Number(a.weekly_ecm) : null,
      getValKey: (a) => a.weekly_ecm != null ? String(Math.round(Number(a.weekly_ecm))) : '__EMPTY__',
      getValLabel: (a) => a.weekly_ecm != null ? `${Math.round(Number(a.weekly_ecm))} ק"ג` : '(ללא)',
      getSort: (a) => a.weekly_ecm != null ? Number(a.weekly_ecm) : null,
    },
    {
      key: 'last_scc', label: 'רת"ס<br>אחרון', title: 'רת"ס אחרון', kind: 'num_values', rangeLabel: 'רת"ס (מ־ / עד)',
      getVal: (a) => (a.last_scc != null && Number(a.last_scc) > 0) ? Number(a.last_scc) : null,
      getValKey: (a) => (a.last_scc != null && Number(a.last_scc) > 0) ? String(Math.round(Number(a.last_scc))) : '__EMPTY__',
      getValLabel: (a) => (a.last_scc != null && Number(a.last_scc) > 0) ? fmtNum(a.last_scc, 0) : '(ללא)',
      getSort: (a) => (a.last_scc != null && Number(a.last_scc) > 0) ? Number(a.last_scc) : null,
    },
    {
      key: 'marked_for_exit', label: 'מסומנות<br>ליציאה', title: 'מסומנות ליציאה', kind: 'category', align: 'center',
      getValKey: (a) => a.marked_for_exit ? 'YES' : 'NO',
      getValLabel: (a) => a.marked_for_exit ? 'V (מסומנת ליציאה)' : 'לא מסומנת',
      getSort: (a) => a.marked_for_exit ? 1 : 0,
    },
    {
      key: 'review_label', label: 'בדיקה', kind: 'category',
      getValKey: (a) => a.needs_review ? (a.review_reason || 'בדיקה') : 'OK',
      getValLabel: (a) => a.needs_review ? (a.review_reason || 'דורש בדיקה') : 'תקין',
      getSort: (a) => a.needs_review ? 1 : 0,
    },
  ];

  function createController(opts) {
    injectStylesOnce();
    const state = {
      rawAnimals: [],
      colFilters: {}, // colKey -> { values?: Set<string>, min?: number|null, max?: number|null, reproStatuses?: Set<string> }
      sortKey: null,
      sortDir: 'asc',
      openPopKey: null,
    };

    const getCol = (k) => COLUMNS.find((c) => c.key === k);

    function isColFiltered(k) {
      const f = state.colFilters[k];
      if (!f) return false;
      if (f.values && f.values.size > 0) return true;
      if (f.reproStatuses && f.reproStatuses.size > 0) return true;
      if (f.min !== null && f.min !== undefined && f.min !== '') return true;
      if (f.max !== null && f.max !== undefined && f.max !== '') return true;
      return false;
    }

    function matchesColumn(a, col, f) {
      if (!f) return true;
      if (col.kind === 'repro') {
        const r = getReproInfo(a);
        if (f.reproStatuses && f.reproStatuses.size > 0 && !f.reproStatuses.has(r.status)) return false;
        const hasMin = f.min !== null && f.min !== undefined && f.min !== '';
        const hasMax = f.max !== null && f.max !== undefined && f.max !== '';
        if (hasMin || hasMax) {
          if (r.days === null) return false;
          if (hasMin && r.days < Number(f.min)) return false;
          if (hasMax && r.days > Number(f.max)) return false;
        }
        return true;
      }
      if (f.values && f.values.size > 0) {
        const vk = col.getValKey(a);
        if (!f.values.has(vk)) return false;
      }
      const hasMin = f.min !== null && f.min !== undefined && f.min !== '';
      const hasMax = f.max !== null && f.max !== undefined && f.max !== '';
      if (hasMin || hasMax) {
        const v = col.getVal ? col.getVal(a) : null;
        if (v === null || v === undefined || typeof v !== 'number' || Number.isNaN(v)) return false;
        if (hasMin && v < Number(f.min)) return false;
        if (hasMax && v > Number(f.max)) return false;
      }
      return true;
    }

    function getFilteredSortedRows() {
      const activeKeys = Object.keys(state.colFilters).filter(isColFiltered);
      let rows = state.rawAnimals.filter((a) => {
        for (const k of activeKeys) {
          const col = getCol(k);
          if (col && !matchesColumn(a, col, state.colFilters[k])) return false;
        }
        return true;
      });
      if (state.sortKey) {
        const col = getCol(state.sortKey);
        if (col && col.getSort) {
          const mult = state.sortDir === 'asc' ? 1 : -1;
          rows = [...rows].sort((ra, rb) => {
            const va = col.getSort(ra);
            const vb = col.getSort(rb);
            const ea = (va === null || va === undefined || va === '');
            const eb = (vb === null || vb === undefined || vb === '');
            if (ea && eb) return 0;
            if (ea) return 1;
            if (eb) return -1;
            if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * mult;
            return String(va).localeCompare(String(vb), 'he', { numeric: true }) * mult;
          });
        }
      }
      return rows;
    }

    function formatChipText(col, f) {
      const parts = [];
      if (f.reproStatuses && f.reproStatuses.size > 0) {
        const lbls = { preg: 'הרה', insem: 'לאחר הזרעה', open: 'ללא הזרעה' };
        parts.push(Array.from(f.reproStatuses).map((s) => lbls[s] || s).join(', '));
      }
      if (f.values && f.values.size > 0) {
        const arr = Array.from(f.values);
        const shown = arr.slice(0, 3).map((v) => v === '__EMPTY__' ? 'ללא' : v).join(', ');
        parts.push(arr.length > 3 ? `${shown} (+${arr.length - 3})` : shown);
      }
      const hasMin = f.min !== null && f.min !== undefined && f.min !== '';
      const hasMax = f.max !== null && f.max !== undefined && f.max !== '';
      if (hasMin && hasMax) parts.push(`${f.min}–${f.max}`);
      else if (hasMin) parts.push(`≥ ${f.min}`);
      else if (hasMax) parts.push(`≤ ${f.max}`);
      return `${col.title || col.label.replace(/<br>/g, ' ')}: ${parts.join(' · ')}`;
    }

    function buildHeaderHtml(tableId) {
      return `<thead><tr>${COLUMNS.map((col) => {
        if (col.filterable === false) {
          return `<th style="text-align:center;" data-nosort="true">${col.label}</th>`;
        }
        const sortedAsc = state.sortKey === col.key && state.sortDir === 'asc';
        const sortedDesc = state.sortKey === col.key && state.sortDir === 'desc';
        const sortArrow = sortedAsc ? ' ▲' : (sortedDesc ? ' ▼' : '');
        const act = isColFiltered(col.key);
        return `<th data-nosort="true" ${col.align === 'center' ? 'style="text-align:center;"' : ''}>
          <span class="bht-th-inner">
            <span class="bht-th-lbl" data-bht-sort="${esc(col.key)}" data-bht-id="${esc(tableId)}">${col.label}${sortArrow}</span>
            <button type="button" class="bht-flt-btn ${act ? 'active' : ''}" data-bht-filter="${esc(col.key)}" data-bht-id="${esc(tableId)}" title="סנן עמודה">🔽</button>
          </span>
        </th>`;
      }).join('')}</tr></thead>`;
    }

    function buildRowHtml(a, idx) {
      const age = formatCowAge(a.age_days);
      const repro = getReproInfo(a);
      const insemNo = (a.last_insemination_no != null && Number(a.last_insemination_no) > 0) ? String(a.last_insemination_no) : '—';
      const avgMilk = a.weekly_avg_milk != null ? Number(a.weekly_avg_milk) : null;
      const avgEcm = a.weekly_ecm != null ? Number(a.weekly_ecm) : null;
      const scc = (a.last_scc != null && Number(a.last_scc) > 0) ? Number(a.last_scc) : null;
      const uMilk = typeof opts.milkDrillUrlFn === 'function' ? opts.milkDrillUrlFn(a) : '';
      return `
        <tr class="clickable-row" data-cow-tag="${esc(a.farm_tag)}">
          <td style="text-align:center;color:var(--muted,#52627A);">${idx + 1}</td>
          <td><span class="tag-link">${esc(a.farm_tag)}</span></td>
          <td title="${esc(a.current_group || '')}">${esc(formatShortGroup(a.current_group))}</td>
          <td title="${esc(age.title)}">${esc(age.text)}</td>
          <td>${esc(a.lactation ?? '—')}</td>
          <td>${esc(a.days_in_milk ?? '—')}</td>
          <td>${repro.html}</td>
          <td>${esc(insemNo)}</td>
          <td>${avgMilk !== null ? (uMilk ? `<a class="metric-link" href="${esc(uMilk)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${fmtNum(avgMilk, 1)}</a>` : fmtNum(avgMilk, 1)) : '—'}</td>
          <td>${avgEcm !== null ? (uMilk ? `<a class="metric-link" href="${esc(uMilk)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${fmtNum(avgEcm, 1)}</a>` : fmtNum(avgEcm, 1)) : '—'}</td>
          <td>${scc !== null ? fmtNum(scc, 0) : '—'}</td>
          <td style="text-align:center;">${a.marked_for_exit ? '<span class="badge badge-warn">V</span>' : '—'}</td>
          <td title="${esc(a.needs_review ? (a.review_reason || 'בדיקה') : 'תקין')}">${a.needs_review ? `<span class="badge badge-danger bht-cell-clip">${esc(a.review_reason || 'בדיקה')}</span>` : '<span class="badge badge-mint">תקין</span>'}</td>
        </tr>`;
    }

    function renderActiveChips() {
      const host = opts.activeChipsEl ? document.getElementById(opts.activeChipsEl) : null;
      if (!host) return;
      const activeKeys = Object.keys(state.colFilters).filter(isColFiltered);
      if (!activeKeys.length) {
        host.style.display = 'none';
        host.innerHTML = '';
        return;
      }
      host.style.display = 'flex';
      host.innerHTML = `
        <span style="font-weight:800;color:#1B365D;">סינונים פעילים:</span>
        ${activeKeys.map((k) => {
          const col = getCol(k);
          return `<span class="bht-chip">${esc(formatChipText(col, state.colFilters[k]))}<button type="button" data-bht-clear-chip="${esc(k)}" title="בטל">✕</button></span>`;
        }).join('')}
        <button type="button" class="bht-reset-btn" data-bht-clear-all="1">🗑 נקה הכל</button>
      `;
      host.querySelectorAll('[data-bht-clear-chip]').forEach((btn) => {
        btn.addEventListener('click', () => {
          delete state.colFilters[btn.getAttribute('data-bht-clear-chip')];
          renderTable();
        });
      });
      const clearAll = host.querySelector('[data-bht-clear-all]');
      if (clearAll) {
        clearAll.addEventListener('click', () => {
          state.colFilters = {};
          renderTable();
        });
      }
    }

    function getStateSnapshot() {
      const serFilters = {};
      Object.keys(state.colFilters).forEach((k) => {
        const f = state.colFilters[k];
        if (!f) return;
        const item = {};
        if (f.values && f.values.size) item.values = Array.from(f.values);
        if (f.reproStatuses && f.reproStatuses.size) item.reproStatuses = Array.from(f.reproStatuses);
        if (f.min !== null && f.min !== undefined && f.min !== '') item.min = Number(f.min);
        if (f.max !== null && f.max !== undefined && f.max !== '') item.max = Number(f.max);
        if (Object.keys(item).length) serFilters[k] = item;
      });
      return { colFilters: serFilters, sortKey: state.sortKey, sortDir: state.sortDir };
    }

    function applyStateSnapshot(saved, shouldRender = true) {
      if (!saved || typeof saved !== 'object') return;
      const next = {};
      const src = saved.colFilters || {};
      Object.keys(src).forEach((k) => {
        const f = src[k];
        if (!f || typeof f !== 'object') return;
        const obj = {};
        if (Array.isArray(f.values) && f.values.length) obj.values = new Set(f.values.map(String));
        if (Array.isArray(f.reproStatuses) && f.reproStatuses.length) obj.reproStatuses = new Set(f.reproStatuses.map(String));
        if (f.min !== null && f.min !== undefined && f.min !== '') obj.min = Number(f.min);
        if (f.max !== null && f.max !== undefined && f.max !== '') obj.max = Number(f.max);
        if (obj.values || obj.reproStatuses || obj.min !== undefined || obj.max !== undefined) next[k] = obj;
      });
      state.colFilters = next;
      state.sortKey = saved.sortKey || null;
      state.sortDir = saved.sortDir === 'desc' ? 'desc' : 'asc';
      if (shouldRender && state.rawAnimals.length) renderTable();
    }

    function renderTable() {
      const table = document.getElementById(opts.tableId);
      if (!table) return;
      const rows = getFilteredSortedRows();
      table.classList.add('bht-table');
      table.innerHTML = `${buildHeaderHtml(opts.tableId)}<tbody>${
        rows.length
          ? rows.map((a, idx) => buildRowHtml(a, idx)).join('')
          : '<tr><td colspan="13" class="empty-state">לא נמצאו פרות התואמות לסינון הנוכחי.</td></tr>'
      }</tbody>`;

      table.querySelectorAll('[data-bht-sort]').forEach((el) => {
        el.addEventListener('click', (ev) => {
          ev.stopPropagation();
          const key = el.getAttribute('data-bht-sort');
          if (state.sortKey === key) state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
          else { state.sortKey = key; state.sortDir = 'asc'; }
          renderTable();
        });
      });
      table.querySelectorAll('[data-bht-filter]').forEach((btn) => {
        btn.addEventListener('click', (ev) => {
          ev.stopPropagation();
          openFilterPopover(btn.getAttribute('data-bht-filter'), btn);
        });
      });
      table.querySelectorAll('tbody tr[data-cow-tag]').forEach((tr) => {
        tr.addEventListener('click', () => {
          const tag = tr.getAttribute('data-cow-tag');
          if (tag && typeof opts.onRowClick === 'function') opts.onRowClick(tag);
        });
      });

      renderActiveChips();
      if (typeof opts.onStateChange === 'function') {
        opts.onStateChange(getStateSnapshot());
      }
      if (typeof opts.onAfterRender === 'function') {
        opts.onAfterRender({ totalCount: state.rawAnimals.length, filteredCount: rows.length });
      }
    }

    function closePopover() {
      document.querySelectorAll('.bht-popover-bg, .bht-popover').forEach((n) => n.remove());
      state.openPopKey = null;
    }

    function openFilterPopover(colKey, anchorEl) {
      closePopover();
      const col = getCol(colKey);
      if (!col) return;
      state.openPopKey = colKey;
      const curF = state.colFilters[colKey] || {};
      const selValues = new Set(curF.values || []);
      const selRepro = new Set(curF.reproStatuses || []);

      // Distinct values from ALL loaded rows (excluding this column's own filter so choices stay discoverable)
      const otherKeys = Object.keys(state.colFilters).filter((k) => k !== colKey && isColFiltered(k));
      const baseRows = state.rawAnimals.filter((a) => {
        for (const k of otherKeys) {
          const c = getCol(k);
          if (c && !matchesColumn(a, c, state.colFilters[k])) return false;
        }
        return true;
      });

      const valCounts = new Map();
      const valLabels = new Map();
      if (col.kind !== 'repro' && col.getValKey) {
        baseRows.forEach((a) => {
          const vk = col.getValKey(a);
          const vl = col.getValLabel(a);
          valCounts.set(vk, (valCounts.get(vk) || 0) + 1);
          if (!valLabels.has(vk)) valLabels.set(vk, vl);
        });
      }
      const distinctEntries = Array.from(valCounts.entries()).sort((ea, eb) => {
        if (ea[0] === '__EMPTY__') return 1;
        if (eb[0] === '__EMPTY__') return -1;
        return String(ea[0]).localeCompare(String(eb[0]), 'he', { numeric: true });
      });

      const reproCounts = { preg: 0, insem: 0, open: 0 };
      if (col.kind === 'repro') {
        baseRows.forEach((a) => { reproCounts[getReproInfo(a).status]++; });
      }

      const bg = document.createElement('div');
      bg.className = 'bht-popover-bg';
      bg.addEventListener('click', closePopover);

      const pop = document.createElement('div');
      pop.className = 'bht-popover';
      const titleTxt = col.title || col.label.replace(/<br>/g, ' ');
      const showRange = col.kind === 'num_values' || col.kind === 'repro';
      const showReproStatus = col.kind === 'repro';
      const showValuesList = col.kind !== 'repro' && distinctEntries.length > 0;

      pop.innerHTML = `
        <div class="bht-pop-hdr">
          <span>סינון: ${esc(titleTxt)}</span>
          <button type="button" style="background:none;border:none;font-size:15px;cursor:pointer;color:#64748b;" id="bhtPopClose">✕</button>
        </div>
        <div class="bht-pop-sort">
          <button type="button" class="${state.sortKey===colKey && state.sortDir==='asc'?'active':''}" id="bhtSortAsc">▲ קטן → גדול</button>
          <button type="button" class="${state.sortKey===colKey && state.sortDir==='desc'?'active':''}" id="bhtSortDesc">▼ גדול → קטן</button>
        </div>
        ${showReproStatus ? `
          <div style="font-size:11.5px;font-weight:700;color:#52627A;margin-bottom:4px;">סטטוס רבייה:</div>
          <div class="bht-val-list" style="max-height:110px;">
            ${[
              ['preg', `הרה (${reproCounts.preg})`],
              ['insem', `לאחר הזרעה (${reproCounts.insem})`],
              ['open', `ללא הזרעה / פתוחה (${reproCounts.open})`],
            ].map(([rk, rl]) => `
              <div class="bht-val-item">
                <label><input type="checkbox" class="bht-repro-cb" value="${rk}" ${selRepro.has(rk)?'checked':''} /> <span>${esc(rl)}</span></label>
              </div>`).join('')}
          </div>` : ''}
        ${showRange ? `
          <div style="font-size:11.5px;font-weight:700;color:#52627A;margin-bottom:4px;">${esc(col.rangeLabel || 'טווח מ־ / עד')}:</div>
          <div class="bht-range-row">
            <input type="number" step="any" id="bhtRangeMin" placeholder="מ־" value="${curF.min != null ? esc(curF.min) : ''}" />
            <input type="number" step="any" id="bhtRangeMax" placeholder="עד" value="${curF.max != null ? esc(curF.max) : ''}" />
          </div>` : ''}
        ${showValuesList ? `
          ${distinctEntries.length > 7 ? `<input type="search" class="bht-val-search" id="bhtValSearch" placeholder="חפש ערך ברשימה..." />` : ''}
          <div class="bht-val-actions">
            <span>בחירה מרובה (${distinctEntries.length}):</span>
            <span style="display:flex;gap:8px;">
              <button type="button" id="bhtSelAllVals">בחר הכל</button>
              <button type="button" id="bhtClrAllVals">נקה סימון</button>
            </span>
          </div>
          <div class="bht-val-list" id="bhtValListBox">
            ${distinctEntries.map(([vk, cnt]) => `
              <div class="bht-val-item" data-val-lbl="${esc(valLabels.get(vk))}">
                <label><input type="checkbox" class="bht-val-cb" value="${esc(vk)}" ${selValues.has(vk)?'checked':''} /> <span>${esc(valLabels.get(vk))}</span></label>
                <span class="bht-val-cnt">${cnt}</span>
              </div>`).join('')}
          </div>` : ''}
        <div class="bht-pop-foot">
          <button type="button" class="bht-btn-apply" id="bhtPopApply">✓ החל סינון</button>
          <button type="button" class="bht-btn-clear" id="bhtPopClear">נקה עמודה</button>
        </div>
      `;

      document.body.appendChild(bg);
      document.body.appendChild(pop);

      // Position intelligently inside viewport (anchored under header button on desktop, centered near top on small mobile)
      const rect = anchorEl.getBoundingClientRect();
      const pw = pop.offsetWidth || 295;
      const ph = pop.offsetHeight || 300;
      let left = Math.max(10, Math.min(window.innerWidth - pw - 10, rect.right - pw));
      if (window.innerWidth < 520) left = Math.max(10, (window.innerWidth - pw) / 2);
      let top = rect.bottom + 6;
      if (top + ph > window.innerHeight - 10) top = Math.max(10, window.innerHeight - ph - 10);
      pop.style.left = `${Math.round(left)}px`;
      pop.style.top = `${Math.round(top)}px`;

      pop.querySelector('#bhtPopClose').addEventListener('click', closePopover);
      pop.querySelector('#bhtSortAsc').addEventListener('click', () => {
        state.sortKey = colKey; state.sortDir = 'asc'; closePopover(); renderTable();
      });
      pop.querySelector('#bhtSortDesc').addEventListener('click', () => {
        state.sortKey = colKey; state.sortDir = 'desc'; closePopover(); renderTable();
      });
      const valSearch = pop.querySelector('#bhtValSearch');
      if (valSearch) {
        valSearch.addEventListener('input', () => {
          const q = valSearch.value.trim().toLowerCase();
          pop.querySelectorAll('#bhtValListBox .bht-val-item').forEach((item) => {
            const txt = (item.getAttribute('data-val-lbl') || '').toLowerCase();
            item.style.display = !q || txt.includes(q) ? 'flex' : 'none';
          });
        });
      }
      const selAllBtn = pop.querySelector('#bhtSelAllVals');
      if (selAllBtn) {
        selAllBtn.addEventListener('click', () => {
          pop.querySelectorAll('#bhtValListBox .bht-val-item').forEach((item) => {
            if (item.style.display !== 'none') item.querySelector('.bht-val-cb').checked = true;
          });
        });
      }
      const clrAllBtn = pop.querySelector('#bhtClrAllVals');
      if (clrAllBtn) {
        clrAllBtn.addEventListener('click', () => {
          pop.querySelectorAll('.bht-val-cb').forEach((cb) => { cb.checked = false; });
        });
      }

      const applyFn = () => {
        const nextF = {};
        const checkedVals = Array.from(pop.querySelectorAll('.bht-val-cb:checked')).map((cb) => cb.value);
        if (checkedVals.length > 0 && checkedVals.length < distinctEntries.length) {
          nextF.values = new Set(checkedVals);
        }
        const checkedRepro = Array.from(pop.querySelectorAll('.bht-repro-cb:checked')).map((cb) => cb.value);
        if (checkedRepro.length > 0 && checkedRepro.length < 3) {
          nextF.reproStatuses = new Set(checkedRepro);
        }
        const rMinEl = pop.querySelector('#bhtRangeMin');
        const rMaxEl = pop.querySelector('#bhtRangeMax');
        if (rMinEl && rMinEl.value.trim() !== '') nextF.min = Number(rMinEl.value.trim());
        if (rMaxEl && rMaxEl.value.trim() !== '') nextF.max = Number(rMaxEl.value.trim());

        if (nextF.values || nextF.reproStatuses || nextF.min !== undefined || nextF.max !== undefined) {
          state.colFilters[colKey] = nextF;
        } else {
          delete state.colFilters[colKey];
        }
        closePopover();
        renderTable();
      };

      pop.querySelector('#bhtPopApply').addEventListener('click', applyFn);
      pop.querySelector('#bhtPopClear').addEventListener('click', () => {
        delete state.colFilters[colKey];
        closePopover();
        renderTable();
      });
      pop.querySelectorAll('#bhtRangeMin, #bhtRangeMax').forEach((inp) => {
        inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') applyFn(); });
      });
    }

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && state.openPopKey) closePopover();
    });

    return {
      setAnimals(animals) {
        state.rawAnimals = Array.isArray(animals) ? animals : [];
        renderTable();
      },
      setFilter(colKey, filterObj) {
        if (!filterObj) delete state.colFilters[colKey];
        else state.colFilters[colKey] = filterObj;
        renderTable();
      },
      clearAllFilters() {
        state.colFilters = {};
        renderTable();
      },
      getFilteredAnimals: getFilteredSortedRows,
      getState: getStateSnapshot,
      restoreState: applyStateSnapshot,
      render: renderTable,
    };
  }

  global.BakaiHerdTable = { createController, formatCowAge, formatShortGroup, getReproInfo };
})(window);
