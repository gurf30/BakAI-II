/**
 * BakAI-II Shared Vet Cow Card Component.
 * Shared across:
 *   1. Vet Visit Cow Exam Screen (/app/vet/) - summary above exam form, zoomable charts & history below
 *   2. Cow Card App Vet Mode (/app/cowcard/?mode=vet)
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

  function shortGrp(g) {
    const s = String(g ?? '').trim().replace(/\s+/g, ' ');
    if (!s) return '—';
    const mm = s.match(/^חולבות\s*(\d+)$/);
    if (mm) return `ח${mm[1]}`;
    return ({
      'חולבות': 'חול׳', 'יבשות': 'יב׳', 'עגלות הרות': 'עג.הר',
      'לול ישן': 'לול', 'פיטום': 'פיט׳', 'יונקים': 'יונק׳', 'יונקים - ישן': 'יונק.י', 'EXITED': 'יצאה',
    })[s] || s;
  }

  function calcAgeText(birthIso, snapAgeMonths) {
    if (birthIso) {
      const bd = new Date(String(birthIso).slice(0, 10) + 'T00:00:00');
      if (!Number.isNaN(bd.getTime())) {
        const d = Math.max(0, Math.floor((Date.now() - bd.getTime()) / 86400000));
        if (d < 60) return `${d} ימים`;
        if (d < 365) return `${Math.round(d / 30.4375)} חוד׳`;
        return `${(d / 365.25).toFixed(1)} שנים`;
      }
    }
    if (snapAgeMonths != null) {
      const m = Number(snapAgeMonths);
      return m >= 12 ? `${(m / 12).toFixed(1)} שנים` : `${m.toFixed(0)} חוד׳`;
    }
    return '';
  }

  const isEmptyTx = (v) => {
    const s = String(v ?? '').trim();
    return !s || /^(כללי|ללא|ללא טיפול|ללא תרופה|אין|אין טיפול|אין תרופה|none|null|-|—)$/i.test(s);
  };

  const CAT_LABELS = {
    DIAG_TREAT: 'אבחנה וטיפול', VET_VISIT: 'זימון רופא', VET_VISIT_DETAIL: 'פירוט ביקור רופא',
    AFIMILK_DISTRESS: 'מצוקה (אפיפארם)', INSEM: 'הזרעה', INSEMINATION: 'הזרעה',
    CALVING: 'המלטה', ABORTION: 'הפלה', DRY_OFF: 'ייבוש', EXIT: 'יציאה',
    PREG_CHECK: 'בדיקת הריון', NOA_EVENT: 'אירוע נעה', BCS: 'ציון גופני',
  };

  const GYN_CATS = new Set(['INSEM', 'INSEMINATION', 'CALVING', 'ABORTION', 'PREG_CHECK', 'DRY_OFF']);

  function injectCssOnce() {
    if (document.getElementById('bakaiVetCowCardCss')) return;
    const style = document.createElement('style');
    style.id = 'bakaiVetCowCardCss';
    style.textContent = `
      .bvc-summary-card {
        background: linear-gradient(135deg, #EFF4FA 0%, #FFFFFF 100%);
        border: 1.5px solid #B6C7DE; border-radius: 14px; padding: 12px 14px; margin-bottom: 12px;
      }
      .bvc-summary-head { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; justify-content: space-between; margin-bottom: 7px; }
      .bvc-badges { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
      .bvc-pill { display: inline-flex; align-items: center; gap: 4px; padding: 2px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 800; white-space: nowrap; }
      .bvc-pill-navy { background: #1B365D; color: #fff; }
      .bvc-pill-red { background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }
      .bvc-pill-amber { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
      .bvc-pill-green { background: #dcfce7; color: #166534; border: 1px solid #bbf7d0; }
      .bvc-narrative { font-size: 13.5px; line-height: 1.55; color: #111C2D; font-weight: 600; }
      .bvc-kpi-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(108px, 1fr)); gap: 6px; margin-top: 9px; }
      .bvc-kpi { background: #fff; border: 1px solid #D6DFEA; border-radius: 9px; padding: 6px 8px; }
      .bvc-kpi .l { font-size: 10.5px; color: #52627A; font-weight: 700; }
      .bvc-kpi .v { font-size: 13.5px; color: #1B365D; font-weight: 900; margin-top: 1px; font-variant-numeric: tabular-nums; }
      .bvc-trend-note {
        margin-top: 7px; padding: 6px 10px; border-radius: 9px; font-size: 12.5px; font-weight: 800;
        display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
      }
      .bvc-trend-note.up { background: #dcfce7; color: #166534; border: 1px solid #bbf7d0; }
      .bvc-trend-note.down { background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }
      .bvc-trend-note.stable { background: #EFF4FA; color: #1B365D; border: 1px solid #CBD5E1; }
      .bvc-recent-box {
        margin-top: 8px; padding-top: 7px; border-top: 1px solid #D6DFEA;
      }
      .bvc-recent-row {
        display: flex; gap: 6px; align-items: baseline; font-size: 12px; color: #111C2D; padding: 2px 0;
      }
      .bvc-section-card { background: #fff; border: 1px solid #D6DFEA; border-radius: 14px; padding: 12px 14px; margin-top: 12px; }
      .bvc-toolbar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; justify-content: space-between; margin-bottom: 8px; }
      .bvc-btn {
        border: 1px solid #CBD5E1; background: #fff; color: #1B365D; border-radius: 8px;
        padding: 4px 9px; font-size: 11.5px; font-weight: 800; cursor: pointer; font-family: inherit;
      }
      .bvc-btn.active { background: #1B365D; color: #fff; border-color: #1B365D; }
      .bvc-ev-banner {
        margin-top: 7px; padding: 7px 10px; border-radius: 9px; background: #EFF4FA;
        border: 1px solid #B6C7DE; font-size: 12px; color: #1B365D;
      }
      .bvc-ev-list { display: flex; flex-direction: column; gap: 6px; max-height: 360px; overflow-y: auto; }
      .bvc-ev-item {
        background: #FAFBFD; border: 1px solid #E2E8F0; border-radius: 10px; padding: 8px 10px;
        cursor: pointer; transition: border-color 0.12s, background 0.12s;
      }
      .bvc-ev-item:hover { border-color: #93B4D8; background: #EFF4FA; }
      .bvc-ev-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 11.5px; color: #52627A; margin-bottom: 3px; }
      .bvc-modal-bg {
        position: fixed; inset: 0; background: rgba(15,23,42,0.68); z-index: 1600;
        display: none; align-items: center; justify-content: center; padding: 10px;
      }
      .bvc-modal-bg.open { display: flex; }
      .bvc-modal-box {
        background: #fff; border-radius: 14px; width: 100%; max-width: 960px; max-height: 92vh;
        overflow: auto; padding: 14px 16px; direction: rtl; box-shadow: 0 22px 52px rgba(0,0,0,0.32);
      }
    `;
    document.head.appendChild(style);
  }

  function formatEvText(ev) {
    const p = ev.payload || {}, f = p.fields || p;
    if (ev.event_category === 'INSEM' || ev.event_category === 'INSEMINATION') {
      const im = ev.insem_meta || {};
      const bull = im.bull_name || String(f['שם פר'] || '').trim() || '—';
      const bid = im.bull_id || String(f['מספר פר'] || '').trim();
      return `פר: <strong>${esc(bull)}</strong>${bid ? ` (#${esc(bid)})` : ''}`;
    }
    if (ev.event_category === 'DIAG_TREAT') {
      const desc = String(f['תאור הארוע'] || '').trim();
      const rx = (lbl) => {
        const m = desc.match(new RegExp(`(?:^|,)\\s*${lbl}:\\s*(.+?)(?=(?:,\\s*(?:אבחנה|תרופה|טיפול|הערות|רופא|סיבת זימון):)|$)`));
        return m ? m[1].trim() : '';
      };
      const diag = String(f['אבחנה'] || f['diagnosis'] || '').trim() || rx('אבחנה');
      const treat = String(f['טיפול'] || f['treatment'] || '').trim() || rx('טיפול');
      const med = String(f['תרופה'] || f['medication'] || '').trim() || rx('תרופה');
      const vet = String(f['רופא'] || f['vet_name'] || '').trim() || rx('רופא');
      const notes = String(f['הערות'] || f['notes'] || '').trim() || rx('הערות');
      const parts = [];
      if (diag) parts.push(`אבחנה: <strong>${esc(diag)}</strong>`);
      if (!isEmptyTx(treat)) parts.push(`טיפול: <strong>${esc(treat)}</strong>`);
      if (!isEmptyTx(med)) parts.push(`תרופה: <strong>${esc(med)}</strong>`);
      if (vet) parts.push(`רופא: ${esc(vet)}`);
      if (notes) parts.push(`הערות: ${esc(notes)}`);
      return parts.join(' · ') || esc(desc || p.event_type || 'טיפול');
    }
    if (ev.event_category === 'NOA_EVENT') {
      const st = String(f['סוג ארוע'] || '').trim();
      const desc = String(f['תאור הארוע'] || '').trim();
      return [st && `<strong>${esc(st)}</strong>`, desc && esc(desc)].filter(Boolean).join(' · ') || 'אירוע נעה';
    }
    if (ev.event_category === 'AFIMILK_DISTRESS') {
      return `<strong>${esc(f['alert_code'] || f['תאור הארוע'] || 'התראת מצוקה')}</strong>`;
    }
    return esc(f['תאור הארוע'] || f['אבחנה'] || ev.event_category || '');
  }

  function isMeaningfulRecentProblem(ev) {
    const p = ev.payload || {}, f = p.fields || p;
    const cat = String(ev.event_category || '');
    if (cat === 'AFIMILK_DISTRESS') return { date: ev.date, text: String(f['alert_code'] || 'מצוקה (אפיפארם)').trim() };
    if (cat === 'ABORTION') return { date: ev.date, text: 'הפלה' };
    if (cat === 'CALVING') return { date: ev.date, text: 'המלטה' };
    if (cat === 'DIAG_TREAT') {
      const desc = String(f['תאור הארוע'] || '').trim();
      const diag = String(f['אבחנה'] || f['diagnosis'] || '').trim() || desc;
      if (!diag || /^(כללי|נבדקה|אין|בסדר)$/i.test(diag)) return null;
      if (diag.includes('קטוז') && (diag.includes('שליל') || diag.includes('ללא'))) return null;
      const med = String(f['תרופה'] || '').trim();
      return { date: ev.date, text: !isEmptyTx(med) ? `${diag} (${med})` : diag };
    }
    return null;
  }

  function buildVetVerbalSummary(data, visitCow) {
    const c = (data && data.cow) || {};
    const s = c.snapshot || {};
    const vc = visitCow || {};
    const tag = c.farm_tag || vc.cow_number || '';
    const grpFull = c.current_group || vc.group_num || '';
    const ageTxt = calcAgeText(c.birth_date, s.age_months);
    const lac = s.lactation ?? vc.lactation;
    const dim = s.days_in_milk ?? vc.dim;
    const dpreg = Number(s.days_pregnant ?? vc.days_preg ?? 0);
    const dinsem = Number(s.days_since_insemination ?? vc.days_insem ?? 0);
    const insemNo = s.last_insemination_no ?? vc.insem_count ?? 0;
    const lastMilk = c.last_daily_yield ?? null;
    const weekEcm = c.weekly_ecm ?? null;

    const whoPart = `פרה #${tag}${grpFull ? ` בקבוצה ${shortGrp(grpFull)} (${grpFull})` : ''}${ageTxt ? `, גיל ${ageTxt}` : ''}`;

    const reproPart = dpreg > 0
      ? `בהריון ${dpreg} ימים`
      : (dinsem > 0 ? `${dinsem} ימים מהזרעה #${insemNo || '?'}` : (insemNo > 0 ? `${insemNo} הזרעות` : 'פתוחה'));
    const prodPart = [
      lac != null ? `תחלובה ${lac}` : null,
      dim != null ? `${dim} ימ״ח` : null,
      reproPart,
      lastMilk != null ? `חלב אחרון ${fmtNum(lastMilk, 1)} ל׳` : null,
      weekEcm != null ? `חמ״מ ${fmtNum(weekEcm, 1)} ק״ג` : null,
    ].filter(Boolean).join(' · ');

    const cutoffMs = Date.now() - 120 * 86400000;
    const probs = [];
    const seen = new Set();
    for (const ev of (data && data.recent_events) || []) {
      const dtMs = ev.date ? new Date(String(ev.date).slice(0, 10) + 'T00:00:00').getTime() : 0;
      if (dtMs && dtMs < cutoffMs) continue;
      const pr = isMeaningfulRecentProblem(ev);
      if (!pr) continue;
      const lbl = `${fmtDateIl(pr.date).slice(0, 5)}: ${pr.text}`;
      if (!seen.has(pr.text) && probs.length < 3) {
        seen.add(pr.text);
        probs.push(lbl);
      }
    }
    const ceSum = (data && data.cattleeye_summary) || null;
    if (ceSum && ceSum.latest_mobility != null && Number(ceSum.latest_mobility) >= 40) {
      probs.push(`צליעה CattleEye: ציון ${fmtNum(ceSum.latest_mobility, 0)}`);
    }

    const probPart = probs.length
      ? `בעיות ואירועים עיקריים לאחרונה: ${probs.join(' · ')}.`
      : 'ללא בעיות בריאות חריגות ב־120 הימים האחרונים.';

    return { whoPart, prodPart, probPart };
  }

  function computeMilkTrend7d(noaMilkRows, visitCow) {
    if (visitCow && visitCow.milk_trend && visitCow.milk_trend.summary) return visitCow.milk_trend;
    const valid = (noaMilkRows || [])
      .filter((r) => r && r.milk_kg != null && !Number.isNaN(Number(r.milk_kg)))
      .sort((a, b) => String(b.milk_date).localeCompare(String(a.milk_date)));
    if (valid.length < 4) return null;
    const mcnts = valid.slice(0, 10).map((r) => Number(r.milkings_count || 0)).filter((n) => n > 0).sort((a, b) => a - b);
    const typ = mcnts.length ? mcnts[Math.floor(mcnts.length / 2)] : 0;
    let rows = valid;
    if (typ >= 2 && rows.length >= 5) {
      const m0 = Number(rows[0].milkings_count || 0), m1 = Number(rows[1].milkings_count || 0);
      if (m0 > 0 && m0 < typ && m1 >= typ) rows = rows.slice(1);
    }
    if (rows.length < 4) return null;
    const rec = rows.slice(0, 3), prev = rows.slice(3, 7);
    if (!prev.length) return null;
    const avgRec = rec.reduce((s, r) => s + Number(r.milk_kg), 0) / rec.length;
    const avgPrev = prev.reduce((s, r) => s + Number(r.milk_kg), 0) / prev.length;
    if (avgPrev <= 0.5 && avgRec <= 0.5) return null;
    const deltaL = avgRec - avgPrev;
    const deltaPct = avgPrev > 0.5 ? (deltaL / avgPrev) * 100 : 0;
    if (deltaPct >= 6 && deltaL >= 1.5) {
      return { direction: 'up', label: 'עולה', summary: `חלב עולה בשבוע האחרון (+${fmtNum(deltaL, 1)} ל׳, +${fmtNum(deltaPct, 0)}% · ממוצע ${fmtNum(avgRec, 1)} ל׳)` };
    }
    if (deltaPct <= -6 && deltaL <= -1.5) {
      return { direction: 'down', label: 'יורד', summary: `חלב יורד בשבוע האחרון (${fmtNum(deltaL, 1)} ל׳, ${fmtNum(deltaPct, 0)}% · ממוצע ${fmtNum(avgRec, 1)} ל׳)` };
    }
    return { direction: 'stable', label: 'יציב', summary: `חלב יציב בשבוע האחרון (ממוצע ${fmtNum(avgRec, 1)} ל׳)` };
  }

  function renderSummaryCard(containerOrId, data, visitCow) {
    injectCssOnce();
    const host = typeof containerOrId === 'string' ? document.getElementById(containerOrId) : containerOrId;
    if (!host || !data || !data.cow) return;

    const c = data.cow || {}, s = c.snapshot || {}, vc = visitCow || {};
    const ceSum = data.cattleeye_summary || null;
    const { whoPart, prodPart, probPart } = buildVetVerbalSummary(data, vc);
    const trend = computeMilkTrend7d(data.noa_milk_history, vc);
    const trendIcon = trend ? (trend.direction === 'up' ? '📈' : (trend.direction === 'down' ? '📉' : '➡️')) : '';

    const rawRecent = (data.recent_events || [])
      .filter((ev) => !['MILKING', 'HERD_SNAPSHOT', 'HERD_ALL_SNAPSHOT'].includes(ev.event_category))
      .slice(0, 4);
    const vcRecent = Array.isArray(vc.recent_events_list) ? vc.recent_events_list.slice(0, 4) : [];
    const recentHtml = rawRecent.length
      ? rawRecent.map((ev) => {
          const f = (ev.payload && ev.payload.fields) || ev.payload || {};
          const lbl = ev.event_category === 'NOA_EVENT' && f['סוג ארוע'] ? String(f['סוג ארוע']).trim() : (CAT_LABELS[ev.event_category] || ev.event_category);
          return `<div class="bvc-recent-row">
            <span style="color:#52627A;font-weight:800;white-space:nowrap;">${esc(fmtDateIl(ev.date).slice(0, 5))}</span>
            <span class="bvc-pill" style="background:#EFF4FA;color:#1B365D;font-size:10.5px;padding:1px 6px;">${esc(lbl)}</span>
            <span style="min-width:0;">${formatEvText(ev)}</span>
          </div>`;
        }).join('')
      : vcRecent.map((ev) => `
          <div class="bvc-recent-row">
            <span style="color:#52627A;font-weight:800;white-space:nowrap;">${esc(ev.date_il || fmtDateIl(ev.date).slice(0, 5))}</span>
            <span class="bvc-pill" style="background:#EFF4FA;color:#1B365D;font-size:10.5px;padding:1px 6px;">${esc(ev.label || '')}</span>
            <span style="min-width:0;">${esc(ev.text || '')}</span>
          </div>`).join('');

    const badges = [];
    if (c.current_group || vc.group_num) {
      badges.push(`<span class="bvc-pill bvc-pill-navy" title="${esc(c.current_group || vc.group_num)}">${esc(shortGrp(c.current_group || vc.group_num))}</span>`);
    }
    if (vc.in_distress) {
      badges.push(`<span class="bvc-pill bvc-pill-red">🔴 מצוקה: ${esc(vc.distress_alert || 'אפיפארם')}</span>`);
    }
    if (vc.has_followup_summon || vc.needs_followup) {
      badges.push(`<span class="bvc-pill bvc-pill-amber">🔁 זימון חוזר${vc.followup_reason ? ': ' + esc(vc.followup_reason) : ''}</span>`);
    }
    if (c.marked_for_exit) {
      badges.push('<span class="bvc-pill bvc-pill-red">מסומנת ליציאה</span>');
    }
    if (ceSum && ceSum.latest_mobility != null && Number(ceSum.latest_mobility) >= 60) {
      badges.push(`<span class="bvc-pill bvc-pill-amber">🦶 צליעה ${fmtNum(ceSum.latest_mobility, 0)}</span>`);
    }

    host.innerHTML = `
      <div class="bvc-summary-card">
        <div class="bvc-summary-head">
          <strong style="font-size:14px;color:#1B365D;">🩺 תקציר כרטיס פרה (מצב וטרינר)</strong>
          <div class="bvc-badges">${badges.join('')}</div>
        </div>
        <div class="bvc-narrative">
          <div>${esc(whoPart)}.</div>
          <div style="margin-top:3px;color:#2B4C7E;">${esc(prodPart)}.</div>
          <div style="margin-top:3px;">${esc(probPart)}</div>
        </div>
        ${trend ? `<div class="bvc-trend-note ${esc(trend.direction)}">${trendIcon} <span>${esc(trend.summary)}</span></div>` : ''}
        <div class="bvc-kpi-strip">
          <div class="bvc-kpi"><div class="l">חלב / חמ״מ</div><div class="v">${fmtNum(c.last_daily_yield, 1)} / ${fmtNum(c.weekly_ecm, 1)}</div></div>
          <div class="bvc-kpi"><div class="l">תחלובה / ימ״ח</div><div class="v">${esc(s.lactation ?? '—')} / ${esc(s.days_in_milk ?? '—')}</div></div>
          <div class="bvc-kpi"><div class="l">הריון / הזרעה</div><div class="v">${s.days_pregnant > 0 ? `${esc(s.days_pregnant)} הרה` : (s.days_since_insemination > 0 ? `${esc(s.days_since_insemination)} הז׳` : '—')} (#${esc(s.last_insemination_no ?? 0)})</div></div>
          <div class="bvc-kpi"><div class="l">רת״ס אחרון</div><div class="v">${esc(s.last_scc ?? '—')}</div></div>
          ${ceSum ? `<div class="bvc-kpi"><div class="l">צליעה / צ.ג.</div><div class="v">${fmtNum(ceSum.latest_mobility, 0)} · ${fmtNum(ceSum.latest_bcs, 2)}</div></div>` : ''}
        </div>
        ${recentHtml ? `
          <div class="bvc-recent-box">
            <div style="font-size:11.5px;font-weight:800;color:#52627A;margin-bottom:3px;">📋 אירועים אחרונים:</div>
            ${recentHtml}
          </div>` : ''}
      </div>
    `;
  }

  function ensureModal() {
    injectCssOnce();
    let bg = document.getElementById('bvcGenericModal');
    if (bg) return bg;
    bg = document.createElement('div');
    bg.id = 'bvcGenericModal';
    bg.className = 'bvc-modal-bg';
    bg.innerHTML = `
      <div class="bvc-modal-box">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px;">
          <strong id="bvcModalTitle" style="font-size:15px;color:#1B365D;"></strong>
          <button type="button" class="bvc-btn" id="bvcModalCloseBtn">✕ סגור</button>
        </div>
        <div id="bvcModalBody"></div>
      </div>
    `;
    const closeFn = () => bg.classList.remove('open');
    bg.addEventListener('click', (e) => { if (e.target === bg) closeFn(); });
    bg.querySelector('#bvcModalCloseBtn').addEventListener('click', closeFn);
    document.body.appendChild(bg);
    return bg;
  }

  function eventMatchesLayer(ev, layer) {
    if (layer === 'all') return true;
    const cat = String(ev.event_category || ev.category || '');
    const grps = Array.isArray(ev.event_groups) ? ev.event_groups : null;
    if (grps) return grps.includes(layer);
    const isGyn = GYN_CATS.has(cat);
    return layer === 'gynecology' ? isGyn : !isGyn;
  }

  function buildMilkRows(data) {
    const map = new Map();
    (data.noa_milk_history || []).forEach((r) => {
      if (r.milk_kg != null || r.ecm_kg != null) map.set(r.milk_date, { ...r });
    });
    (data.milk_reviews || []).forEach((rv) => {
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

  function getFilteredPts(allRows, st) {
    let base = allRows;
    if (st.selectedLac !== 'ALL') {
      const byLac = allRows.filter((p) => String(p.lactation ?? '') === String(st.selectedLac));
      if (byLac.length) base = byLac;
    }
    if (st.range !== 'LAC' && st.range !== 'ALL') {
      base = base.slice(-Number(st.range));
    }
    if (st.zoomStart && st.zoomEnd) {
      const z = base.filter((p) => p.milk_date >= st.zoomStart && p.milk_date <= st.zoomEnd);
      if (z.length >= 2) return z;
    }
    return base;
  }

  function buildProductionSvgHtml(pts, chartEvents, reviews, st, bigMode) {
    if (!pts.length) {
      return { html: '<div style="text-align:center;padding:24px;color:#52627A;font-size:13px;">אין נתוני חליבה בטווח זה.</div>', meta: null };
    }
    const minDate = pts[0].milk_date;
    const maxDate = pts[pts.length - 1].milk_date;
    const visEvents = (chartEvents || []).filter((ev) => ev.date >= minDate && ev.date <= maxDate && eventMatchesLayer(ev, st.evLayer));
    const visReviews = (reviews || []).filter((rv) => rv.review_date >= minDate && rv.review_date <= maxDate).sort((a, b) => a.review_date.localeCompare(b.review_date));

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

    const W = bigMode ? 760 : 590;
    const H = bigMode ? 310 : 242;
    const padL = 38, padR = 40, padT = 40, padB = 24;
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

    const mSegs = buildSegs((p) => p.milk_kg, yKg);
    const eSegs = buildSegs((p) => p.ecm_kg, yKg);
    const fSegs = buildSegs((p) => p.fat_pct, yPct);
    const prSegs = buildSegs((p) => p.protein_pct, yPct);

    const evPins = visEvents.map((ev, idx) => {
      let bi = pts.findIndex((p) => p.milk_date >= ev.date);
      if (bi < 0) bi = pts.length - 1;
      const ex = xAt(bi).toFixed(1);
      const col = ev.color || '#7c3aed';
      return `<g style="cursor:pointer" data-bvc-ev-idx="${idx}">
        <line x1="${ex}" y1="${padT - 18}" x2="${ex}" y2="${padT + pH}" stroke="${col}" stroke-width="1" stroke-dasharray="3 2" opacity="0.55" style="pointer-events:none"/>
        <rect x="${Number(ex) - 8}" y="4" width="16" height="16" rx="8" fill="${col}" stroke="#fff" stroke-width="1.2"/>
        <text x="${ex}" y="15" text-anchor="middle" font-size="8.5" font-weight="800" fill="#fff" style="pointer-events:none">${esc(ev.code || 'א')}</text>
      </g>`;
    }).join('');

    const rvPins = visReviews.map((rv, idx) => {
      let bi = pts.findIndex((p) => p.milk_date >= rv.review_date);
      if (bi < 0) bi = pts.length - 1;
      const rx = xAt(bi), rxStr = rx.toFixed(1);
      const fc = rv.fat_pct != null ? yPct(rv.fat_pct).toFixed(1) : null;
      const pc = rv.protein_pct != null ? yPct(rv.protein_pct).toFixed(1) : null;
      return `<g style="cursor:pointer" data-bvc-rv-idx="${idx}">
        <line x1="${rxStr}" y1="${padT - 2}" x2="${rxStr}" y2="${padT + pH}" stroke="#2B4C7E" stroke-width="1.1" stroke-dasharray="2 2" opacity="0.5" style="pointer-events:none"/>
        ${fc ? `<circle cx="${rxStr}" cy="${fc}" r="3.5" fill="#d97706" stroke="#fff" stroke-width="1"/>` : ''}
        ${pc ? `<circle cx="${rxStr}" cy="${pc}" r="3.5" fill="#2B4C7E" stroke="#fff" stroke-width="1"/>` : ''}
        <rect x="${(rx - 7.5).toFixed(1)}" y="21" width="15" height="14" rx="4" fill="#2B4C7E" stroke="#d97706" stroke-width="1.1"/>
        <text x="${rxStr}" y="31" text-anchor="middle" font-size="8.5" font-weight="800" fill="#fff" style="pointer-events:none">ב</text>
      </g>`;
    }).join('');

    const midDt = pts.length > 2 ? pts[Math.floor(pts.length / 2)].milk_date : '';
    const selInfo = st.selectedBanner || '';

    const html = `
      <div style="display:flex;gap:10px;flex-wrap:wrap;font-size:11.5px;margin-bottom:6px;align-items:center;">
        <strong style="color:#1d4ed8;">━━ חלב (ק״ג)</strong>
        <strong style="color:#8b4513;">━━ חמ״מ (ק״ג)</strong>
        <strong style="color:#d97706;">┅ שומן %</strong>
        <strong style="color:#2B4C7E;">┅ חלבון %</strong>
        <span style="color:#52627A;">אירועים: ${visEvents.length} · ביקורות: ${visReviews.length}</span>
      </div>
      <div style="${bigMode ? '' : 'cursor:zoom-in;'}" data-bvc-svg-wrap="1">
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;background:#fff;border:1px solid #D6DFEA;border-radius:10px;display:block;">
          <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + pH}" stroke="#e2e8f0"/>
          <line x1="${W - padR}" y1="${padT}" x2="${W - padR}" y2="${padT + pH}" stroke="#e2e8f0"/>
          <line x1="${padL}" y1="${padT + pH}" x2="${W - padR}" y2="${padT + pH}" stroke="#cbd5e1"/>
          <text x="${padL - 4}" y="${padT + 8}" text-anchor="end" font-size="10" fill="#1d4ed8">${Math.round(maxKg)}</text>
          <text x="${padL - 4}" y="${padT + pH}" text-anchor="end" font-size="10" fill="#64748b">0</text>
          <text x="${W - padR + 4}" y="${padT + 8}" font-size="10" fill="#d97706">${pctMax.toFixed(1)}%</text>
          <text x="${W - padR + 4}" y="${padT + pH}" font-size="10" fill="#2B4C7E">${pctMin.toFixed(1)}%</text>
          ${mSegs.map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#1d4ed8" stroke-width="2.1"/>`).join('')}
          ${eSegs.map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#8b4513" stroke-width="2.1"/>`).join('')}
          ${fSegs.map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#d97706" stroke-width="1.6" stroke-dasharray="4 2"/>`).join('')}
          ${prSegs.map((s) => `<polyline points="${s.join(' ')}" fill="none" stroke="#2B4C7E" stroke-width="1.6" stroke-dasharray="3 2"/>`).join('')}
          ${evPins}
          ${rvPins}
          <text x="${padL}" y="${H - 5}" font-size="10" fill="#64748b">${esc(fmtDateIl(minDate))}</text>
          ${midDt ? `<text x="${padL + pW / 2}" y="${H - 5}" text-anchor="middle" font-size="10" fill="#64748b">${esc(fmtDateIl(midDt))}</text>` : ''}
          <text x="${W - padR}" y="${H - 5}" text-anchor="end" font-size="10" fill="#64748b">${esc(fmtDateIl(maxDate))}</text>
        </svg>
      </div>
      ${selInfo ? `<div class="bvc-ev-banner">${selInfo}</div>` : (!bigMode ? '<div style="font-size:11px;color:#64748b;margin-top:5px;">💡 העבר סמן על הגרף לערכים מדויקים, לחץ על סימן אירוע לפרטים, או לחץ להגדלה וזום.</div>' : '')}
    `;
    return { html, meta: { W, padL, padR, padT, pH, xAt, yKg, yPct, visEvents, visReviews } };
  }

  function renderAnalyticsAndHistory(containerOrId, opts) {
    injectCssOnce();
    const host = typeof containerOrId === 'string' ? document.getElementById(containerOrId) : containerOrId;
    if (!host || !opts || !opts.cowData) return;

    const data = opts.cowData;
    const farmId = opts.farmId || data.farm_id || '0320013';
    const c = data.cow || {};
    const farmTag = c.farm_tag || '';
    const lacSummary = data.lactation_milk_summary || [];
    const allMilkRows = buildMilkRows(data);
    const chartEvents = data.chart_events || [];
    const reviews = data.milk_reviews || [];
    const allEvents = (data.recent_events || []).filter((ev) => !['MILKING', 'HERD_SNAPSHOT', 'HERD_ALL_SNAPSHOT'].includes(ev.event_category));

    const st = {
      view: 'chart', // 'chart' | 'table'
      range: '10',
      selectedLac: lacSummary.length ? String(lacSummary[0].lactation) : 'ALL',
      evLayer: 'all', // 'all' | 'health' | 'gynecology'
      histFilter: 'all', // 'all' | 'health' | 'gynecology'
      zoomStart: null,
      zoomEnd: null,
      touchBrush: false,
      selectedBanner: '',
    };

    const rumContainerId = `bvcRum_${Math.random().toString(36).slice(2, 8)}`;
    const ceContainerId = `bvcCattleEye_${Math.random().toString(36).slice(2, 8)}`;

    function bindChartPinHandlers(scopeEl, pts, redrawFn, meta, isModal, basePts, readoutEl) {
      const visEvents = (meta && meta.visEvents) || [];
      const visReviews = (meta && meta.visReviews) || [];

      scopeEl.querySelectorAll('[data-bvc-ev-idx]').forEach((g) => {
        g.addEventListener('click', (ev) => {
          ev.stopPropagation();
          const item = visEvents[Number(g.getAttribute('data-bvc-ev-idx'))];
          if (item) {
            st.selectedBanner = `<strong>📌 ${esc(fmtDateIl(item.date))} · ${esc(item.label || item.category)}:</strong> ${esc(item.summary || '')}`;
            redrawFn();
          }
        });
      });
      scopeEl.querySelectorAll('[data-bvc-rv-idx]').forEach((g) => {
        g.addEventListener('click', (ev) => {
          ev.stopPropagation();
          const rv = visReviews[Number(g.getAttribute('data-bvc-rv-idx'))];
          if (rv) {
            st.selectedBanner = `<strong>🧪 ביקורת חלב ${esc(fmtDateIl(rv.review_date))}:</strong> חלב ${fmtNum(rv.milk_kg, 1)} · חמ״מ ${fmtNum(rv.ecm_kg, 1)} · שומן ${rv.fat_pct != null ? fmtNum(rv.fat_pct, 2) + '%' : '—'} · חלבון ${rv.protein_pct != null ? fmtNum(rv.protein_pct, 2) + '%' : '—'}${rv.scc != null ? ' · רת״ס ' + esc(rv.scc) : ''}`;
            redrawFn();
          }
        });
      });

      const svgWrap = scopeEl.querySelector('[data-bvc-svg-wrap]');
      if (svgWrap && meta && global.BakaiChartKit) {
        global.BakaiChartKit.attachInteractiveChart({
          wrapEl: svgWrap,
          points: pts,
          xAtIdx: meta.xAt,
          padL: meta.padL, padR: meta.padR, padT: meta.padT, pH: meta.pH, W: meta.W,
          isModal,
          touchBrush: st.touchBrush,
          readoutEl,
          ignoreSelector: '[data-bvc-ev-idx],[data-bvc-rv-idx]',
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
          onOpenZoom: openMilkZoomModal,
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
            const curSpan = i2 - i1;
            if (factor < 1 && curSpan <= 4) return;
            let newSpan = Math.round(curSpan * factor);
            if (factor < 1 && newSpan >= curSpan) newSpan = Math.max(4, curSpan - 2);
            if (factor > 1 && newSpan <= curSpan) newSpan = curSpan + 2;
            if (newSpan >= basePts.length - 1) {
              st.zoomStart = null; st.zoomEnd = null; redrawFn(); return;
            }
            newSpan = Math.max(4, Math.min(basePts.length - 1, newSpan));
            const anchor = i1 + curSpan * Math.max(0, Math.min(1, ratio));
            const n1 = Math.max(0, Math.min(basePts.length - 1 - newSpan, Math.round(anchor - newSpan * ratio)));
            st.zoomStart = basePts[n1].milk_date;
            st.zoomEnd = basePts[n1 + newSpan].milk_date;
            redrawFn();
          } : null,
        });
      }
    }

    function openMilkZoomModal() {
      const bg = global.BakaiChartKit ? global.BakaiChartKit.ensureZoomModal() : ensureModal();
      const title = bg.querySelector('#bckZoomTitle') || bg.querySelector('#bvcModalTitle');
      const body = bg.querySelector('#bckZoomBody') || bg.querySelector('#bvcModalBody');
      title.textContent = `📈 גרף ייצור, מוצקים ואירועים מוגדל · פרה #${farmTag}`;

      const drawZoom = () => {
        const basePts = getFilteredPts(allMilkRows, { ...st, zoomStart: null, zoomEnd: null });
        const pts = getFilteredPts(allMilkRows, st);
        const built = buildProductionSvgHtml(pts, chartEvents, reviews, st, true);
        const lastPt = pts.length ? pts[pts.length - 1] : null;
        const lacOpts = '<option value="ALL">כל התחלובות</option>' + lacSummary.map((l) => `<option value="${esc(l.lactation)}" ${String(l.lactation) === st.selectedLac ? 'selected' : ''}>תחלובה ${esc(l.lactation)}</option>`).join('');
        body.innerHTML = `
          <div class="bvc-toolbar" style="margin-bottom:10px;">
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              ${['10', '30', '90', 'LAC'].map((rk) => `<button type="button" class="bvc-btn ${st.range === rk ? 'active' : ''}" data-zm-r="${rk}">${rk === 'LAC' ? 'תחלובה' : rk + 'י׳'}</button>`).join('')}
              <select class="bvc-btn" id="bvcZmLacSel">${lacOpts}</select>
            </div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              <button type="button" class="bvc-btn ${st.evLayer === 'all' ? 'active' : ''}" data-zm-ev="all">כל האירועים</button>
              <button type="button" class="bvc-btn ${st.evLayer === 'health' ? 'active' : ''}" data-zm-ev="health">בריאות</button>
              <button type="button" class="bvc-btn ${st.evLayer === 'gynecology' ? 'active' : ''}" data-zm-ev="gynecology">גניקולוגיה</button>
            </div>
            <div style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;">
              <button type="button" class="bvc-btn" id="bvcZmIn" title="התקרב">➕ זום</button>
              <button type="button" class="bvc-btn" id="bvcZmOut" title="התרחק">➖ התרחק</button>
              <button type="button" class="bvc-btn" id="bvcZmPanL" title="קדימה בזמן">◀</button>
              <button type="button" class="bvc-btn" id="bvcZmPanR" title="אחורה בזמן">▶</button>
              <button type="button" class="bvc-btn ${st.touchBrush ? 'active' : ''}" id="bvcZmTouchBrush" title="בנייד: גרור אצבע לבחירת חלק מהטווח">✂️ בחר טווח</button>
              ${st.zoomStart ? '<button type="button" class="bvc-btn" id="bvcZmReset">↺ איפוס</button>' : ''}
            </div>
          </div>
          <div id="bvcZmSvgBox">${built.html}</div>
          <div class="bck-readout" id="bvcZmReadout">
            ${lastPt ? `<span>${st.touchBrush ? 'גרור על הגרף לבחירת טווח · ' : 'הזז סמן או גרור טווח לזום · '}אחרון ${esc(fmtDateIl(lastPt.milk_date))}: חלב <strong>${fmtNum(lastPt.milk_kg, 1)}</strong> · חמ״מ <strong>${fmtNum(lastPt.ecm_kg, 1)}</strong></span>` : 'אין נתונים'}
          </div>
        `;
        body.querySelectorAll('[data-zm-r]').forEach((b) => b.addEventListener('click', () => {
          st.range = b.getAttribute('data-zm-r'); st.zoomStart = null; st.zoomEnd = null; drawZoom(); drawMain();
        }));
        body.querySelector('#bvcZmLacSel')?.addEventListener('change', (e) => {
          st.selectedLac = e.target.value; st.zoomStart = null; st.zoomEnd = null; drawZoom(); drawMain();
        });
        body.querySelectorAll('[data-zm-ev]').forEach((b) => b.addEventListener('click', () => {
          st.evLayer = b.getAttribute('data-zm-ev'); drawZoom(); drawMain();
        }));
        body.querySelector('#bvcZmTouchBrush')?.addEventListener('click', () => { st.touchBrush = !st.touchBrush; drawZoom(); });
        const zoomSpan = (factor) => {
          if (!basePts.length) return;
          let i1 = st.zoomStart ? basePts.findIndex((p) => p.milk_date >= st.zoomStart) : 0;
          let i2 = st.zoomEnd ? basePts.findIndex((p) => p.milk_date >= st.zoomEnd) : basePts.length - 1;
          if (i1 < 0) i1 = 0; if (i2 < 0) i2 = basePts.length - 1;
          const span = i2 - i1;
          if (factor < 1 && span <= 4) return;
          const newSpan = Math.round(span * factor);
          if (newSpan >= basePts.length - 1) { st.zoomStart = null; st.zoomEnd = null; drawZoom(); return; }
          const clamped = Math.max(4, Math.min(basePts.length - 1, newSpan));
          const mid = Math.round((i1 + i2) / 2);
          const n1 = Math.max(0, Math.min(basePts.length - 1 - clamped, Math.round(mid - clamped / 2)));
          st.zoomStart = basePts[n1].milk_date;
          st.zoomEnd = basePts[n1 + clamped].milk_date;
          drawZoom();
        };
        body.querySelector('#bvcZmIn')?.addEventListener('click', () => zoomSpan(0.65));
        body.querySelector('#bvcZmOut')?.addEventListener('click', () => zoomSpan(1.5));
        const pan = (dir) => {
          if (!st.zoomStart || !basePts.length) return;
          let i1 = basePts.findIndex((p) => p.milk_date >= st.zoomStart);
          let i2 = basePts.findIndex((p) => p.milk_date >= st.zoomEnd);
          if (i1 < 0) i1 = 0; if (i2 < 0) i2 = basePts.length - 1;
          const span = Math.max(3, i2 - i1);
          const step = Math.max(1, Math.round(span * 0.35)) * dir;
          const n1 = Math.max(0, Math.min(basePts.length - span - 1, i1 + step));
          const n2 = Math.min(basePts.length - 1, n1 + span);
          st.zoomStart = basePts[n1].milk_date; st.zoomEnd = basePts[n2].milk_date; drawZoom();
        };
        body.querySelector('#bvcZmPanL')?.addEventListener('click', () => pan(-1));
        body.querySelector('#bvcZmPanR')?.addEventListener('click', () => pan(1));
        body.querySelector('#bvcZmReset')?.addEventListener('click', () => { st.zoomStart = null; st.zoomEnd = null; drawZoom(); });
        bindChartPinHandlers(body, pts, drawZoom, built.meta, true, basePts, body.querySelector('#bvcZmReadout'));
      };
      drawZoom();
      bg.classList.add('open');
    }

    function openEventDetail(ev) {
      const bg = ensureModal();
      const title = bg.querySelector('#bvcModalTitle');
      const body = bg.querySelector('#bvcModalBody');
      title.textContent = `${CAT_LABELS[ev.event_category] || ev.event_category} · ${fmtDateIl(ev.date)}`;
      const f = (ev.payload && ev.payload.fields) || ev.payload || {};
      const entries = Object.entries(f).filter(([, v]) => v !== null && v !== '' && typeof v !== 'object');
      body.innerHTML = entries.length
        ? `<table style="width:100%;border-collapse:collapse;font-size:13px;"><tbody>${entries.map(([k, v]) => `<tr><td style="padding:6px;border-bottom:1px solid #e2e8f0;font-weight:700;">${esc(k)}</td><td style="padding:6px;border-bottom:1px solid #e2e8f0;">${esc(v)}</td></tr>`).join('')}</tbody></table>`
        : '<div style="padding:16px;color:#52627A;">אין פרטים נוספים.</div>';
      bg.classList.add('open');
    }

    function drawMain() {
      const pts = getFilteredPts(allMilkRows, st);
      const lacOpts = '<option value="ALL">כל התחלובות</option>' + lacSummary.map((l) => `<option value="${esc(l.lactation)}" ${String(l.lactation) === st.selectedLac ? 'selected' : ''}>תחלובה ${esc(l.lactation)}</option>`).join('');

      let prodBody = '';
      let prodMeta = null;
      if (st.view === 'table') {
        const revRows = [...pts].reverse().slice(0, 150);
        prodBody = revRows.length ? `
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
          </div>` : '<div style="padding:16px;text-align:center;color:#52627A;">אין נתוני חליבה.</div>';
      } else {
        const built = buildProductionSvgHtml(pts, chartEvents, reviews, st, false);
        prodBody = built.html;
        prodMeta = built.meta;
      }

      const snap = c.snapshot || {};
      const hasMilkData = allMilkRows.length > 0
        || reviews.length > 0
        || lacSummary.length > 0
        || Number(snap.lactation || 0) > 0
        || (c.last_daily_yield != null && Number(c.last_daily_yield) > 0);
      const filteredEvents = st.histFilter === 'all'
        ? allEvents
        : allEvents.filter((ev) => eventMatchesLayer(ev, st.histFilter));

      host.innerHTML = `
        ${hasMilkData ? `
        <div class="bvc-section-card">
          <div class="bvc-toolbar">
            <strong style="font-size:14px;color:#1B365D;">📈 ייצור, חמ״מ, מוצקים ואירועים בריאותיים וגניקולוגיים</strong>
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              ${['10', '30', '90', 'LAC'].map((rk) => `<button type="button" class="bvc-btn ${st.range === rk ? 'active' : ''}" data-bvc-r="${rk}">${rk === 'LAC' ? 'תחלובה' : rk + 'י׳'}</button>`).join('')}
              <select class="bvc-btn" id="bvcLacSel">${lacOpts}</select>
              <button type="button" class="bvc-btn ${st.view === 'chart' ? 'active' : ''}" data-bvc-v="chart">גרף</button>
              <button type="button" class="bvc-btn ${st.view === 'table' ? 'active' : ''}" data-bvc-v="table">טבלה</button>
              <button type="button" class="bvc-btn" id="bvcOpenMilkZoomBtn">🔍 הגדל</button>
            </div>
          </div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:7px;align-items:center;">
            <span style="font-size:11.5px;color:#52627A;font-weight:700;">שכבת אירועים על הגרף:</span>
            <button type="button" class="bvc-btn ${st.evLayer === 'all' ? 'active' : ''}" data-bvc-layer="all">הכל</button>
            <button type="button" class="bvc-btn ${st.evLayer === 'health' ? 'active' : ''}" data-bvc-layer="health">בריאות</button>
            <button type="button" class="bvc-btn ${st.evLayer === 'gynecology' ? 'active' : ''}" data-bvc-layer="gynecology">גניקולוגיה</button>
          </div>
          <div id="bvcMilkPlotHost">${prodBody}</div>
        </div>` : ''}

        <div id="${rumContainerId}"></div>
        <div id="${ceContainerId}"></div>

        <div class="bvc-section-card">
          <div class="bvc-toolbar">
            <strong style="font-size:14px;color:#1B365D;">📋 היסטוריית אירועי בריאות וגניקולוגיה (${filteredEvents.length})</strong>
            <div style="display:flex;gap:4px;flex-wrap:wrap;">
              <button type="button" class="bvc-btn ${st.histFilter === 'all' ? 'active' : ''}" data-bvc-hf="all">הכל (${allEvents.length})</button>
              <button type="button" class="bvc-btn ${st.histFilter === 'health' ? 'active' : ''}" data-bvc-hf="health">בריאות וטיפולים</button>
              <button type="button" class="bvc-btn ${st.histFilter === 'gynecology' ? 'active' : ''}" data-bvc-hf="gynecology">גניקולוגיה</button>
            </div>
          </div>
          <div class="bvc-ev-list">
            ${filteredEvents.length ? filteredEvents.slice(0, 80).map((ev, idx) => {
              const f = (ev.payload && ev.payload.fields) || ev.payload || {};
              const lbl = ev.event_category === 'NOA_EVENT' && f['סוג ארוע'] ? String(f['סוג ארוע']).trim() : (CAT_LABELS[ev.event_category] || ev.event_category);
              return `<div class="bvc-ev-item" data-bvc-hist-idx="${idx}">
                <div class="bvc-ev-top">
                  <span class="bvc-pill" style="background:#EFF4FA;color:#1B365D;">${esc(lbl)}</span>
                  <span>${esc(fmtDateIl(ev.date))}</span>
                </div>
                <div style="font-size:12.5px;color:#111C2D;">${formatEvText(ev)}</div>
              </div>`;
            }).join('') : '<div style="text-align:center;padding:18px;color:#52627A;">אין אירועים בקטגוריה זו.</div>'}
          </div>
        </div>
      `;

      host.querySelectorAll('[data-bvc-r]').forEach((b) => b.addEventListener('click', () => {
        st.range = b.getAttribute('data-bvc-r'); st.zoomStart = null; st.zoomEnd = null; drawMain();
      }));
      host.querySelector('#bvcLacSel')?.addEventListener('change', (e) => {
        st.selectedLac = e.target.value; st.zoomStart = null; st.zoomEnd = null; drawMain();
      });
      host.querySelectorAll('[data-bvc-v]').forEach((b) => b.addEventListener('click', () => {
        st.view = b.getAttribute('data-bvc-v'); drawMain();
      }));
      host.querySelectorAll('[data-bvc-layer]').forEach((b) => b.addEventListener('click', () => {
        st.evLayer = b.getAttribute('data-bvc-layer'); drawMain();
      }));
      host.querySelectorAll('[data-bvc-hf]').forEach((b) => b.addEventListener('click', () => {
        st.histFilter = b.getAttribute('data-bvc-hf'); drawMain();
      }));
      host.querySelector('#bvcOpenMilkZoomBtn')?.addEventListener('click', openMilkZoomModal);
      bindChartPinHandlers(host, pts, drawMain, prodMeta, false, pts, null);
      host.querySelectorAll('[data-bvc-hist-idx]').forEach((row) => {
        row.addEventListener('click', () => {
          const item = filteredEvents[Number(row.getAttribute('data-bvc-hist-idx'))];
          if (item) openEventDetail(item);
        });
      });

      if (global.BakaiChartKit) {
        global.BakaiChartKit.renderRuminationSection({
          containerId: rumContainerId,
          cowData: data,
          defaultRange: '10',
        });
      }
      if (global.BakaiCattleEye) {
        global.BakaiCattleEye.renderSection({
          containerId: ceContainerId,
          farmId,
          farmTag,
          defaultRange: '10',
          history: data.cattleeye_history || [],
          summary: data.cattleeye_summary || null,
          vetBcsHistory: data.vet_bcs_history || [],
          chartEvents: data.chart_events || [],
        });
      }
    }

    drawMain();
  }

  global.BakaiVetCowCard = {
    renderSummaryCard,
    renderAnalyticsAndHistory,
    buildVetVerbalSummary,
  };
})(window);
