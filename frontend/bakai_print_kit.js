/**
 * BakAI-II Shared Print Kit (טבלאות, גרף תחלובה וכותרות מותאמות)
 * Renders clean multi-page RTL A4 print views in an isolated iframe without
 * clipping scrollable containers or breaking SPA state/filters.
 */
(function (global) {
  'use strict';

  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  function nowIlLabel() {
    try {
      return new Date().toLocaleString('he-IL', {
        day: '2-digit', month: '2-digit', year: 'numeric',
        hour: '2-digit', minute: '2-digit',
      });
    } catch (_) {
      return new Date().toISOString().slice(0, 16).replace('T', ' ');
    }
  }

  function injectPrintModalCss() {
    if (document.getElementById('bakaiPrintKitCss')) return;
    const st = document.createElement('style');
    st.id = 'bakaiPrintKitCss';
    st.textContent = `
      .bpk-modal-bg {
        position: fixed; inset: 0; z-index: 9998; background: rgba(15, 23, 42, 0.58);
        display: none; align-items: center; justify-content: center; padding: 14px;
      }
      .bpk-modal-bg.open { display: flex; }
      .bpk-modal-box {
        background: #fff; border-radius: 14px; width: min(460px, 100%);
        padding: 16px 18px; direction: rtl; color: #111C2D;
        box-shadow: 0 20px 50px rgba(15, 23, 42, 0.32);
        border: 1px solid #D6DFEA;
      }
      .bpk-modal-box h3 { margin: 0 0 10px; font-size: 16px; color: #1B365D; }
      .bpk-field { margin-bottom: 10px; }
      .bpk-field label { display: block; font-size: 12px; font-weight: 800; color: #52627A; margin-bottom: 4px; }
      .bpk-field input {
        width: 100%; padding: 8px 10px; border: 1.5px solid #B6C7DE; border-radius: 8px;
        font-size: 13.5px; font-family: inherit; box-sizing: border-box;
      }
      .bpk-actions { display: flex; gap: 8px; justify-content: flex-end; margin-top: 12px; flex-wrap: wrap; }
      .bpk-btn {
        border: 1px solid #CBD5E1; background: #fff; color: #1B365D; border-radius: 8px;
        padding: 7px 14px; font-size: 13px; font-weight: 800; cursor: pointer; font-family: inherit;
      }
      .bpk-btn-primary { background: #1B365D; color: #fff; border-color: #1B365D; }
      .bpk-btn-primary:hover { background: #102442; }
      .bpk-btn-wa { background: #15803d; color: #fff; border-color: #15803d; }
      .bpk-btn-wa:hover { background: #166534; }
      .bpk-btn-soft { background: #EFF4FA; color: #1B365D; border-color: #B6C7DE; }
      .bpk-note { font-size: 11px; color: #64748B; margin-top: 6px; min-height: 15px; }
    `;
    document.head.appendChild(st);
  }

  function sanitizeTableHtml(tableEl, opts) {
    if (!tableEl) return '';
    const o = opts || {};
    const clone = tableEl.cloneNode(true);
    clone.removeAttribute('id');
    clone.style.maxHeight = 'none';
    clone.style.overflow = 'visible';

    // Strip interactive filter/sort UI controls inside table headers & explicit no-print elements
    clone.querySelectorAll('.bht-flt-btn, .no-print, [data-bht-sort] > svg').forEach((n) => n.remove());

    // Optionally hide action columns whose header explicitly says 'פעולה'/'פעולות'/'עריכה' when requested
    if (o.hideActionColumns !== false) {
      const ths = Array.from(clone.querySelectorAll('thead th'));
      const hideIdx = [];
      ths.forEach((th, idx) => {
        const t = (th.textContent || '').trim();
        if (t === 'פעולה' || t === 'פעולות' || t === 'עריכה' || th.classList.contains('no-print-col')) {
          hideIdx.push(idx);
        }
      });
      if (hideIdx.length) {
        clone.querySelectorAll('tr').forEach((tr) => {
          const cells = Array.from(tr.children);
          hideIdx.slice().reverse().forEach((i) => {
            if (cells[i]) cells[i].remove();
          });
        });
      }
    }

    clone.querySelectorAll('a').forEach((a) => {
      a.removeAttribute('href');
    });
    return clone.outerHTML;
  }

  function extractTableMatrix(tableEl, opts) {
    const cleanHtml = sanitizeTableHtml(tableEl, opts);
    if (!cleanHtml) return { headers: [], rows: [] };
    const wrap = document.createElement('div');
    wrap.innerHTML = cleanHtml;
    const tbl = wrap.querySelector('table');
    if (!tbl) return { headers: [], rows: [] };
    const cellTxt = (el) => String(el ? el.textContent : '').replace(/\s+/g, ' ').trim();
    const headers = Array.from(tbl.querySelectorAll('thead tr:last-child th, thead tr:first-child th')).map(cellTxt);
    const bodyRows = [];
    tbl.querySelectorAll('tbody tr').forEach((tr) => {
      const tds = Array.from(tr.children);
      if (!tds.length) return;
      if (tds.length === 1 && (tds[0].hasAttribute('colspan') || tds[0].classList.contains('empty-state'))) return;
      const vals = tds.map(cellTxt);
      if (vals.every((v) => !v)) return;
      bodyRows.push(vals);
    });
    return { headers, rows: bodyRows };
  }

  function formatTableForWhatsApp(opts) {
    const o = opts || {};
    const tableEl = typeof o.tableEl === 'string' ? document.querySelector(o.tableEl) : o.tableEl;
    const title = String(o.title || 'טבלת נתונים — BakAI-II').trim();
    const subtitle = String(o.subtitle || '').trim();
    const { headers, rows } = extractTableMatrix(tableEl, o);
    const headLines = [`*${title}*`];
    if (subtitle) headLines.push(subtitle);
    headLines.push(`📅 ${nowIlLabel()} | סה״כ ${rows.length} שורות`);
    headLines.push('');

    const lines = [];
    rows.forEach((vals, idx) => {
      let startCol = 0;
      if (headers[0] === '#' && vals[0] && /^\d+$/.test(vals[0])) startCol = 1;
      const parts = [];
      for (let i = startCol; i < vals.length; i++) {
        const v = vals[i];
        if (!v || v === '—' || v === '-') continue;
        const h = headers[i] || '';
        if (parts.length === 0) {
          parts.push(`*${h ? h + ': ' : ''}${v}*`);
        } else {
          parts.push(h ? `${h}: ${v}` : v);
        }
      }
      if (parts.length) lines.push(`${idx + 1}. ${parts.join(' · ')}`);
    });

    const fullText = headLines.concat(lines).join('\n');
    const MAX_WA_LEN = 1800;
    let waText = fullText;
    let truncatedCount = 0;
    if (waText.length > MAX_WA_LEN) {
      const acc = headLines.slice();
      let len = acc.join('\n').length;
      for (let i = 0; i < lines.length; i++) {
        const nextLen = len + lines[i].length + 1;
        if (nextLen > MAX_WA_LEN - 90) {
          truncatedCount = lines.length - i;
          break;
        }
        acc.push(lines[i]);
        len = nextLen;
      }
      if (truncatedCount > 0) {
        acc.push('', `...ועוד ${truncatedCount} שורות (הרשימה המלאה הועתקה ללוח להדבקה).`);
      }
      waText = acc.join('\n');
    }
    return { waText, fullText, rowCount: rows.length, truncatedCount };
  }

  function buildPrintableDocumentHtml(opts) {
    const o = opts || {};
    const title = String(o.title || 'BakAI-II הדפסה').trim();
    const subtitle = String(o.subtitle || '').trim();
    const landscape = !!o.landscape;
    const bodyHtml = String(o.bodyHtml || '');
    const stampedAt = nowIlLabel();

    return `<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <title>${esc(title)}</title>
  <style>
    @page { size: ${landscape ? 'A4 landscape' : 'A4 portrait'}; margin: 10mm 10mm 12mm; }
    * { box-sizing: border-box; }
    body {
      margin: 0; font-family: 'Segoe UI', Arial, sans-serif; color: #111C2D;
      background: #fff; direction: rtl; font-size: 11.5px; line-height: 1.4;
      -webkit-print-color-adjust: exact; print-color-adjust: exact;
    }
    .bpk-hdr {
      border-bottom: 2px solid #1B365D; padding-bottom: 8px; margin-bottom: 10px;
      display: flex; align-items: flex-end; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    }
    .bpk-hdr h1 { margin: 0; font-size: 19px; color: #1B365D; font-weight: 900; }
    .bpk-sub { margin-top: 3px; font-size: 12px; color: #475569; font-weight: 600; }
    .bpk-meta { font-size: 11px; color: #64748B; text-align: left; white-space: nowrap; }
    .bpk-pre { margin-bottom: 10px; }
    .bpk-kpis {
      display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px;
    }
    .bpk-kpi {
      border: 1px solid #CBD5E1; border-radius: 8px; padding: 5px 10px; background: #F8FAFC;
    }
    .bpk-kpi .lbl { font-size: 10px; color: #52627A; font-weight: 700; }
    .bpk-kpi .val { font-size: 13px; font-weight: 900; color: #1B365D; }
    table { width: 100%; border-collapse: collapse; font-size: 11px; margin-top: 4px; }
    thead { display: table-header-group; }
    tr { break-inside: avoid; page-break-inside: avoid; }
    th, td {
      border: 1px solid #CBD5E1; padding: 4px 6px; text-align: right; vertical-align: middle;
      font-variant-numeric: tabular-nums;
    }
    th { background: #EFF4FA; color: #1B365D; font-weight: 800; }
    tbody tr:nth-child(even) td { background: #FAFBFD; }
    .badge, .pill {
      display: inline-block; padding: 1px 6px; border-radius: 999px;
      border: 1px solid #CBD5E1; font-size: 10px; font-weight: 800;
    }
    .tag-link, .cow-link, .cow-tag-btn {
      font-weight: 800; color: #1B365D; background: none; border: none; padding: 0; font-size: inherit;
    }
    svg { max-width: 100%; height: auto; display: block; }
    .bpk-chart-legend {
      display: flex; gap: 12px; flex-wrap: wrap; font-size: 11.5px; margin-bottom: 6px; font-weight: 800;
    }
    .no-print, button, .bht-flt-btn { display: none !important; }
  </style>
</head>
<body>
  <div class="bpk-hdr">
    <div>
      <h1>${esc(title)}</h1>
      ${subtitle ? `<div class="bpk-sub">${esc(subtitle)}</div>` : ''}
    </div>
    <div class="bpk-meta">BakAI-II · הודפס ${esc(stampedAt)}</div>
  </div>
  ${bodyHtml}
</body>
</html>`;
  }

  function printHtml(opts) {
    const docHtml = buildPrintableDocumentHtml(opts);

    try {
      const oldFrame = document.getElementById('bpkPrintHiddenFrame');
      if (oldFrame) oldFrame.remove();
      const iframe = document.createElement('iframe');
      iframe.id = 'bpkPrintHiddenFrame';
      iframe.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden;';
      document.body.appendChild(iframe);
      const idoc = iframe.contentDocument || iframe.contentWindow.document;
      idoc.open();
      idoc.write(docHtml);
      idoc.close();
      setTimeout(() => {
        try {
          iframe.contentWindow.focus();
          iframe.contentWindow.print();
        } catch (_) {
          const w = window.open('', '_blank');
          if (w) {
            w.document.open();
            w.document.write(docHtml);
            w.document.close();
            setTimeout(() => { try { w.focus(); w.print(); } catch (__) {} }, 250);
          }
        }
      }, 180);
    } catch (_) {
      const w = window.open('', '_blank');
      if (w) {
        w.document.open();
        w.document.write(docHtml);
        w.document.close();
        setTimeout(() => { try { w.focus(); w.print(); } catch (__) {} }, 250);
      }
    }
  }

  function printTable(opts) {
    const o = opts || {};
    const tableEl = typeof o.tableEl === 'string' ? document.querySelector(o.tableEl) : o.tableEl;
    if (!tableEl) {
      alert('לא נמצאה טבלה להדפסה במסך זה.');
      return;
    }
    const tblHtml = sanitizeTableHtml(tableEl, o);
    const bodyHtml = (o.preHtml ? `<div class="bpk-pre">${o.preHtml}</div>` : '') + tblHtml;
    printHtml({
      title: o.title || 'הדפסת טבלה',
      subtitle: o.subtitle || '',
      bodyHtml,
      landscape: o.landscape !== false ? o.landscape : false,
    });
  }

  function openTablePrintDialog(opts) {
    injectPrintModalCss();
    const o = opts || {};
    const tableEl = typeof o.tableEl === 'string' ? document.querySelector(o.tableEl) : o.tableEl;
    if (!tableEl) {
      alert('לא נמצאה טבלה להדפסה.');
      return;
    }

    let bg = document.getElementById('bpkPrintModalBg');
    if (!bg) {
      bg = document.createElement('div');
      bg.id = 'bpkPrintModalBg';
      bg.className = 'bpk-modal-bg no-print';
      bg.innerHTML = `
        <div class="bpk-modal-box" role="dialog" aria-modal="true">
          <h3>🖨️ הדפסת טבלה / שליחה בווטסאפ</h3>
          <div class="bpk-field">
            <label for="bpkTitleInput">כותרת שתופיע בראש הטבלה / ההודעה</label>
            <input id="bpkTitleInput" type="text" placeholder="לדוגמה: רשימת פרות לטיפול / חולבות..." />
          </div>
          <div class="bpk-field">
            <label for="bpkSubInput">כותרת משנה / פרטי סינון (אופציונלי)</label>
            <input id="bpkSubInput" type="text" placeholder="תאריך, קבוצה, הערה..." />
          </div>
          <div class="bpk-field" style="display:flex;align-items:center;gap:7px;">
            <input id="bpkLandscapeChk" type="checkbox" style="width:17px;height:17px;" />
            <label for="bpkLandscapeChk" style="margin:0;cursor:pointer;">הדפסה לרוחב (מומלץ לטבלאות רחבות)</label>
          </div>
          <div class="bpk-note" id="bpkActionNote"></div>
          <div class="bpk-actions">
            <button type="button" class="bpk-btn" id="bpkCancelBtn">ביטול</button>
            <button type="button" class="bpk-btn bpk-btn-soft" id="bpkCopyBtn">📋 העתק טבלה</button>
            <button type="button" class="bpk-btn bpk-btn-soft" id="bpkShareFileBtn" style="display:none;">📎 שתף קובץ</button>
            <button type="button" class="bpk-btn bpk-btn-wa" id="bpkWaBtn">💬 שלח בווטסאפ</button>
            <button type="button" class="bpk-btn bpk-btn-primary" id="bpkConfirmPrintBtn">🖨️ הדפס עכשיו</button>
          </div>
        </div>
      `;
      bg.addEventListener('click', (e) => { if (e.target === bg) bg.classList.remove('open'); });
      bg.querySelector('#bpkCancelBtn').addEventListener('click', () => bg.classList.remove('open'));
      document.body.appendChild(bg);
    }

    const titleInp = bg.querySelector('#bpkTitleInput');
    const subInp = bg.querySelector('#bpkSubInput');
    const landChk = bg.querySelector('#bpkLandscapeChk');
    const confirmBtn = bg.querySelector('#bpkConfirmPrintBtn');
    const waBtn = bg.querySelector('#bpkWaBtn');
    const copyBtn = bg.querySelector('#bpkCopyBtn');
    const shareFileBtn = bg.querySelector('#bpkShareFileBtn');
    const noteEl = bg.querySelector('#bpkActionNote');

    titleInp.value = String(o.defaultTitle || 'טבלת נתונים — BakAI-II');
    subInp.value = String(o.defaultSubtitle || '');
    landChk.checked = o.landscape !== undefined ? !!o.landscape : true;
    if (noteEl) noteEl.textContent = '';

    const runPrint = () => {
      const tVal = titleInp.value.trim() || String(o.defaultTitle || 'טבלת נתונים');
      const sVal = subInp.value.trim();
      const land = !!landChk.checked;
      bg.classList.remove('open');
      printTable({
        tableEl,
        title: tVal,
        subtitle: sVal,
        landscape: land,
        preHtml: o.preHtml || '',
        hideActionColumns: o.hideActionColumns,
      });
    };

    const runWhatsApp = () => {
      const tVal = titleInp.value.trim() || String(o.defaultTitle || 'טבלת נתונים');
      const sVal = subInp.value.trim();
      const fmt = formatTableForWhatsApp({
        tableEl,
        title: tVal,
        subtitle: sVal,
        hideActionColumns: o.hideActionColumns,
      });
      if (!fmt.rowCount) {
        if (noteEl) noteEl.textContent = 'אין שורות נתונים בטבלה לשליחה.';
        return;
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(fmt.fullText).catch(() => {});
      }
      window.open(`https://wa.me/?text=${encodeURIComponent(fmt.waText)}`, '_blank', 'noopener');
      if (fmt.truncatedCount > 0 && noteEl) {
        noteEl.textContent = `נפתחה הודעת ווטסאפ (והטקסט המלא של ${fmt.rowCount} השורות הועתק ללוח).`;
      } else {
        bg.classList.remove('open');
      }
    };

    const runCopy = async () => {
      const tVal = titleInp.value.trim() || String(o.defaultTitle || 'טבלת נתונים');
      const sVal = subInp.value.trim();
      const fmt = formatTableForWhatsApp({
        tableEl,
        title: tVal,
        subtitle: sVal,
        hideActionColumns: o.hideActionColumns,
      });
      try {
        await navigator.clipboard.writeText(fmt.fullText);
        if (noteEl) noteEl.textContent = `✓ הטבלה הועתקה ללוח (${fmt.rowCount} שורות) — אפשר להדביק ישירות בווטסאפ.`;
      } catch (_) {
        window.prompt('העתק את הטבלה לווטסאפ:', fmt.fullText);
      }
    };

    let canNativeFileShare = false;
    try {
      if (navigator.share && navigator.canShare) {
        const probe = new File(['<html></html>'], 'bakai.html', { type: 'text/html' });
        canNativeFileShare = navigator.canShare({ files: [probe] });
      }
    } catch (_) {}
    if (shareFileBtn) {
      shareFileBtn.style.display = canNativeFileShare ? 'inline-block' : 'none';
      shareFileBtn.onclick = async () => {
        const tVal = titleInp.value.trim() || String(o.defaultTitle || 'טבלת נתונים');
        const sVal = subInp.value.trim();
        const tblHtml = sanitizeTableHtml(tableEl, { hideActionColumns: o.hideActionColumns });
        const doc = buildPrintableDocumentHtml({
          title: tVal,
          subtitle: sVal,
          bodyHtml: (o.preHtml ? `<div class="bpk-pre">${o.preHtml}</div>` : '') + tblHtml,
          landscape: !!landChk.checked,
        });
        const safeName = (tVal.replace(/[^\w\u0590-\u05FF-]+/g, '_').slice(0, 40) || 'bakai_table') + '.html';
        try {
          const f = new File([doc], safeName, { type: 'text/html' });
          await navigator.share({ title: tVal, text: sVal || tVal, files: [f] });
        } catch (_) {}
      };
    }

    confirmBtn.onclick = runPrint;
    waBtn.onclick = runWhatsApp;
    copyBtn.onclick = runCopy;
    titleInp.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); runPrint(); } };
    subInp.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); runPrint(); } };

    bg.classList.add('open');
    setTimeout(() => { titleInp.focus(); titleInp.select(); }, 60);
  }

  global.BakaiPrintKit = {
    printHtml,
    printTable,
    openTablePrintDialog,
    sanitizeTableHtml,
    formatTableForWhatsApp,
  };
})(window);
