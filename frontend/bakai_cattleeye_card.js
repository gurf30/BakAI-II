/**
 * BakAI-II Shared CattleEye Card (aligned with BakAI-1 CattleEye integration):
 * - Direct per-cow external link: https://insights.cattleeye.app/monitor/cows/<cow_number>
 * - Latest cow video modal + direct signed MP4 link (/cattleeye-video)
 * - Two separate history charts for every cow:
 *     1. Lameness / Mobility chart (0-100, reference lines 40 / 60 / 75)
 *     2. BCS chart (1.0-5.0, CattleEye curve + overlaid Vet BCS event markers)
 * - Daily numeric table toggle + KPI comparison strip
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

  function fmtDateShort(iso) {
    const m = String(iso ?? '').match(/^(\d{4})-(\d{2})-(\d{2})/);
    return m ? `${m[3]}/${m[2]}` : String(iso || '');
  }

  function insightsUrl(cowNumber) {
    const tag = String(cowNumber ?? '').trim();
    return tag
      ? `https://insights.cattleeye.app/monitor/cows/${encodeURIComponent(tag)}`
      : 'https://insights.cattleeye.app/';
  }

  function drillLamenessUrl(farmId) {
    return `/api/farms/${encodeURIComponent(farmId)}/reports/drilldown?metric=cattleeye_lameness`;
  }

  function injectCssOnce() {
    if (document.getElementById('bakaiCattleEyeCss')) return;
    const style = document.createElement('style');
    style.id = 'bakaiCattleEyeCss';
    style.textContent = `
      .bce-links-bar { display: inline-flex; flex-wrap: wrap; gap: 6px; align-items: center; }
      .bce-btn {
        display: inline-flex; align-items: center; gap: 4px; border-radius: 999px;
        padding: 4px 10px; font-size: 12px; font-weight: 800; cursor: pointer;
        text-decoration: none; border: 1px solid #B6C7DE; background: #fff; color: #1B365D;
      }
      .bce-btn:hover { background: #EFF4FA; }
      .bce-btn-video { background: #1B365D; color: #fff; border-color: #1B365D; }
      .bce-btn-video:hover { background: #2B4C7E; color: #fff; }
      .bce-btn-ext { background: #FFFBEB; color: #92400E; border-color: #FCD34D; }
      .bce-btn-ext:hover { background: #FEF3C7; }
      .bce-card {
        background: var(--surface, #fff); border: 1px solid var(--border, #D6DFEA);
        border-radius: 12px; padding: 11px 13px; margin: 10px 0;
      }
      .bce-hdr { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px; }
      .bce-hdr-controls { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
      .bce-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr)); gap: 8px; margin-bottom: 10px; }
      .bce-kpi { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 9px; padding: 7px 10px; }
      .bce-kpi .k-lbl { font-size: 11px; color: #52627A; font-weight: 700; }
      .bce-kpi .k-val { font-size: 15px; font-weight: 900; margin-top: 2px; }
      .bce-charts-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 10px; }
      .bce-subchart { background: #FAFBFD; border: 1px solid #E2E8F0; border-radius: 10px; padding: 8px 10px; }
      .bce-subchart-title { font-size: 13px; font-weight: 800; color: #1B365D; margin-bottom: 6px; display: flex; justify-content: space-between; align-items: center; gap: 6px; }
      .bce-zoom-trigger { cursor: zoom-in; }
      .bce-zoom-modal-card { max-width: 960px !important; width: 98% !important; }
      .bce-legend { display: flex; flex-wrap: wrap; gap: 10px; font-size: 11px; color: #52627A; margin-top: 5px; align-items: center; }
      .bce-pt-info {
        margin-top: 6px; padding: 5px 8px; border-radius: 7px; background: #EFF4FA;
        border: 1px solid #D6DFEA; font-size: 11.5px; color: #1B365D; display: flex; flex-wrap: wrap; gap: 8px;
      }
      .bce-modal-bg {
        position: fixed; inset: 0; background: rgba(15,23,42,0.65); z-index: 1500;
        display: none; align-items: center; justify-content: center; padding: 14px;
      }
      .bce-modal-bg.open { display: flex; }
      .bce-modal-card {
        background: #fff; border-radius: 14px; max-width: 680px; width: 100%;
        max-height: 90vh; overflow: auto; padding: 14px 16px; direction: rtl;
        box-shadow: 0 20px 50px rgba(0,0,0,0.3);
      }
    `;
    document.head.appendChild(style);
  }

  function authHeaders() {
    const tok = localStorage.getItem('bakai_session_token') || '';
    return tok ? { Authorization: 'Bearer ' + tok } : {};
  }

  function mobColor(v) {
    if (v === null || v === undefined) return '#1B365D';
    if (Number(v) >= 75) return '#b91c1c';
    if (Number(v) >= 60) return '#b45309';
    if (Number(v) >= 40) return '#2563EB';
    return '#15803d';
  }

  function mobLabel(v) {
    if (v === null || v === undefined) return '';
    if (Number(v) >= 75) return 'דחוף';
    if (Number(v) >= 60) return 'מעקב';
    if (Number(v) >= 40) return 'תשומת לב';
    return 'תקין';
  }

  function renderTopBarLinks(farmId, farmTag) {
    injectCssOnce();
    return `<span class="bce-links-bar">
      <button type="button" class="bce-btn bce-btn-video" onclick="window.BakaiCattleEye.openVideo('${esc(farmId)}','${esc(farmTag)}')">🎬 וידאו אחרון (CattleEye)</button>
      <a class="bce-btn bce-btn-ext" href="${esc(insightsUrl(farmTag))}" target="_blank" rel="noopener">🌐 כרטיס ב-CattleEye</a>
      <a class="bce-btn" href="${esc(drillLamenessUrl(farmId))}" target="_blank" rel="noopener">🦶 דוח צליעות</a>
    </span>`;
  }

  function ensureVideoModal() {
    injectCssOnce();
    let bg = document.getElementById('bceVideoModal');
    if (bg) return bg;
    bg = document.createElement('div');
    bg.id = 'bceVideoModal';
    bg.className = 'bce-modal-bg';
    bg.innerHTML = `
      <div class="bce-modal-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px;">
          <strong id="bceVidTitle" style="font-size:15px;color:#1B365D;">🎬 וידאו אחרון מ-CattleEye</strong>
          <button type="button" class="bce-btn" id="bceVidCloseBtn">✕ סגור</button>
        </div>
        <div id="bceVidBody"></div>
      </div>
    `;
    const closeFn = () => {
      const vid = bg.querySelector('video');
      if (vid) try { vid.pause(); } catch {}
      bg.classList.remove('open');
    };
    bg.addEventListener('click', (e) => { if (e.target === bg) closeFn(); });
    bg.querySelector('#bceVidCloseBtn').addEventListener('click', closeFn);
    document.body.appendChild(bg);
    return bg;
  }

  async function openVideo(farmId, farmTag, forceFresh = false) {
    const bg = ensureVideoModal();
    bg.querySelector('.bce-modal-card')?.classList.remove('bce-zoom-modal-card');
    const title = bg.querySelector('#bceVidTitle');
    const body = bg.querySelector('#bceVidBody');
    const cowUrl = insightsUrl(farmTag);
    title.textContent = `🎬 וידאו אחרון מ-CattleEye · פרה #${farmTag}`;
    body.innerHTML = `
      <div style="text-align:center;padding:28px 10px;color:#52627A;font-weight:700;">
        ⏳ שולף קישור לווידאו האחרון של פרה #${esc(farmTag)} מ-CattleEye...
      </div>`;
    bg.classList.add('open');
    try {
      const qs = forceFresh ? '?fresh=1' : '';
      const resp = await fetch(
        `/api/farms/${encodeURIComponent(farmId)}/animals/${encodeURIComponent(farmTag)}/cattleeye-video${qs}`,
        { credentials: 'same-origin', headers: authHeaders() }
      );
      if (!resp.ok) {
        const errObj = await resp.json().catch(() => ({}));
        throw new Error(errObj.detail || `HTTP ${resp.status}`);
      }
      const res = await resp.json();
      if (!res || !res.video_url) {
        throw new Error('לא התקבל קישור וידאו מ-CattleEye עבור פרה זו.');
      }
      body.innerHTML = `
        <video id="bceActiveVideoEl" controls autoplay playsinline preload="metadata"
          style="width:100%;max-height:62vh;border-radius:10px;background:#0f172a;display:block;"
          src="${esc(res.video_url)}"></video>
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;margin-top:10px;">
          <span style="font-size:12px;color:#52627A;">רפת CattleEye: <strong>${esc(res.farm || '')}</strong> · פרה #${esc(res.cow_id || farmTag)}</span>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" class="bce-btn" onclick="window.BakaiCattleEye.openVideo('${esc(farmId)}','${esc(farmTag)}',true)">🔄 רענן קישור</button>
            <a class="bce-btn bce-btn-video" href="${esc(res.video_url)}" target="_blank" rel="noopener">↗ קישור ישיר לווידאו (MP4)</a>
            <a class="bce-btn bce-btn-ext" href="${esc(cowUrl)}" target="_blank" rel="noopener">🌐 כרטיס ב-CattleEye</a>
          </div>
        </div>`;
      const vidEl = body.querySelector('#bceActiveVideoEl');
      if (vidEl && !forceFresh) {
        vidEl.addEventListener('error', () => {
          openVideo(farmId, farmTag, true);
        }, { once: true });
      }
    } catch (err) {
      body.innerHTML = `
        <div style="padding:16px;border-radius:10px;background:#fef2f2;border:1px solid #fecaca;color:#b91c1c;font-size:13px;font-weight:700;">
          לא ניתן לטעון כרגע את הווידאו האחרון לפרה #${esc(farmTag)}: ${esc(err.message || '')}
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;">
          <button type="button" class="bce-btn" onclick="window.BakaiCattleEye.openVideo('${esc(farmId)}','${esc(farmTag)}',true)">🔄 נסה שוב</button>
          <a class="bce-btn bce-btn-ext" href="${esc(cowUrl)}" target="_blank" rel="noopener">🌐 פתח כרטיס פרה ב-CattleEye</a>
          <a class="bce-btn" href="${esc(drillLamenessUrl(farmId))}" target="_blank" rel="noopener">🦶 דוח צליעות במערכת</a>
        </div>`;
    }
  }

  function buildDateAxisMap(datesAsc, padL, pW) {
    const uniq = Array.from(new Set(datesAsc)).sort();
    const minMs = uniq.length ? new Date(uniq[0] + 'T00:00:00').getTime() : Date.now();
    const maxMs = uniq.length ? new Date(uniq[uniq.length - 1] + 'T00:00:00').getTime() : minMs;
    const span = maxMs - minMs;
    return {
      uniq,
      xForDate(dStr) {
        if (uniq.length <= 1 || span <= 0) return padL + pW / 2;
        const ms = new Date(dStr + 'T00:00:00').getTime();
        const ratio = Math.max(0, Math.min(1, (ms - minMs) / span));
        return padL + ratio * pW;
      },
    };
  }

  function renderMobilityChartHtml(cePts, selIdx, bigMode) {
    const pts = cePts.filter((p) => p.mobility_score != null);
    if (!pts.length) {
      return { html: '<div style="text-align:center;padding:24px 8px;color:#52627A;font-size:12.5px;">אין מדידות צליעה מ-CattleEye בטווח זה.</div>', meta: null };
    }
    const W = bigMode ? 760 : 520, H = bigMode ? 270 : 175, padL = 34, padR = 14, padT = 14, padB = 22;
    const pW = W - padL - padR, pH = H - padT - padB;
    const axis = buildDateAxisMap(pts.map((p) => String(p.observed_date_il)), padL, pW);
    const y = (v) => padT + pH - (Math.max(0, Math.min(100, Number(v))) / 100) * pH;
    const pathPts = pts.map((p) => `${axis.xForDate(String(p.observed_date_il)).toFixed(1)},${y(p.mobility_score).toFixed(1)}`).join(' ');
    const y75 = y(75).toFixed(1), y60 = y(60).toFixed(1), y40 = y(40).toFixed(1);
    const midDt = axis.uniq.length > 2 ? axis.uniq[Math.floor(axis.uniq.length / 2)] : null;
    const selPt = (selIdx !== null && pts[selIdx]) ? pts[selIdx] : pts[pts.length - 1];

    const html = `
      <div data-bce-svg="mob">
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;background:#fff;border:1px solid #D6DFEA;border-radius:8px;display:block;">
          <rect x="${padL}" y="${y(100).toFixed(1)}" width="${pW}" height="${(y(75) - y(100)).toFixed(1)}" fill="rgba(239,68,68,0.06)" />
          <rect x="${padL}" y="${y75}" width="${pW}" height="${(y(60) - y(75)).toFixed(1)}" fill="rgba(245,158,11,0.06)" />
          <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + pH}" stroke="#e2e8f0" />
          <line x1="${padL}" y1="${padT + pH}" x2="${W - padR}" y2="${padT + pH}" stroke="#cbd5e1" />
          <line x1="${padL}" y1="${y75}" x2="${W - padR}" y2="${y75}" stroke="#fca5a5" stroke-width="1" stroke-dasharray="4 3" />
          <line x1="${padL}" y1="${y60}" x2="${W - padR}" y2="${y60}" stroke="#fcd34d" stroke-width="1" stroke-dasharray="4 3" />
          <line x1="${padL}" y1="${y40}" x2="${W - padR}" y2="${y40}" stroke="#bfdbfe" stroke-width="1" stroke-dasharray="3 3" />
          <text x="${padL - 4}" y="${padT + 8}" text-anchor="end" font-size="9.5" fill="#1B365D">100</text>
          <text x="${padL - 4}" y="${Number(y75) + 3}" text-anchor="end" font-size="9" fill="#b91c1c">75</text>
          <text x="${padL - 4}" y="${Number(y60) + 3}" text-anchor="end" font-size="9" fill="#b45309">60</text>
          <text x="${padL - 4}" y="${Number(y40) + 3}" text-anchor="end" font-size="9" fill="#2563EB">40</text>
          <text x="${padL - 4}" y="${padT + pH}" text-anchor="end" font-size="9.5" fill="#64748b">0</text>
          <polyline points="${pathPts}" fill="none" stroke="#1B365D" stroke-width="2.2" />
          ${pts.map((p, i) => `
            <circle cx="${axis.xForDate(String(p.observed_date_il)).toFixed(1)}" cy="${y(p.mobility_score).toFixed(1)}"
              r="${selPt === p ? 5 : 3}" fill="${mobColor(p.mobility_score)}" stroke="#fff" stroke-width="1"
              style="cursor:pointer;" data-bce-mob-idx="${i}">
              <title>${esc(p.observed_date_il)}: צליעה ${fmtNum(p.mobility_score, 1)}</title>
            </circle>`).join('')}
          <text x="${padL}" y="${H - 5}" font-size="9.5" fill="#64748b">${esc(fmtDateShort(axis.uniq[0]))}</text>
          ${midDt ? `<text x="${padL + pW / 2}" y="${H - 5}" text-anchor="middle" font-size="9.5" fill="#64748b">${esc(fmtDateShort(midDt))}</text>` : ''}
          <text x="${W - padR}" y="${H - 5}" text-anchor="end" font-size="9.5" fill="#64748b">${esc(fmtDateShort(axis.uniq[axis.uniq.length - 1]))}</text>
        </svg>
      </div>
      <div class="bce-legend">
        <span><strong style="color:#1B365D;">━━</strong> צליעה (0–100)</span>
        <span><strong style="color:#2563EB;">⋯ 40</strong> תשומת לב · <strong style="color:#b45309;">⋯ 60</strong> מעקב · <strong style="color:#b91c1c;">⋯ 75</strong> דחוף</span>
      </div>
      ${selPt && !bigMode ? `
        <div class="bce-pt-info">
          <span>📅 <strong>${esc(selPt.observed_date_il)}</strong></span>
          <span>🦶 ציון צליעה: <strong style="color:${mobColor(selPt.mobility_score)};">${fmtNum(selPt.mobility_score, 1)}</strong> (${esc(mobLabel(selPt.mobility_score))})</span>
          ${selPt.obs_count != null ? `<span>👁️ ${esc(selPt.obs_count)} תצפיות</span>` : ''}
        </div>` : ''}
    `;
    return {
      html,
      meta: {
        pts, W, padL, padR, padT, pH,
        xAt: (i) => axis.xForDate(String(pts[i].observed_date_il)),
        yFn: y,
      },
    };
  }

  function renderBcsChartHtml(cePts, vetPtsAsc, selInfo, bigMode) {
    const ceBcs = cePts.filter((p) => p.bcs != null);
    if (!ceBcs.length && !vetPtsAsc.length) {
      return { html: '<div style="text-align:center;padding:24px 8px;color:#52627A;font-size:12.5px;">אין מדידות צ.ג. (BCS) מ-CattleEye או מווטרינר בטווח זה.</div>', meta: null };
    }
    const allDates = [
      ...ceBcs.map((p) => String(p.observed_date_il)),
      ...vetPtsAsc.map((v) => String(v.date)),
    ];
    const W = bigMode ? 760 : 520, H = bigMode ? 270 : 175, padL = 34, padR = 14, padT = 14, padB = 22;
    const pW = W - padL - padR, pH = H - padT - padB;
    const axis = buildDateAxisMap(allDates, padL, pW);
    const y = (v) => padT + pH - ((Math.max(1.0, Math.min(5.0, Number(v))) - 1.0) / 4.0) * pH;
    const cePath = ceBcs.map((p) => `${axis.xForDate(String(p.observed_date_il)).toFixed(1)},${y(p.bcs).toFixed(1)}`).join(' ');
    const y20 = y(2.0).toFixed(1), y30 = y(3.0).toFixed(1), y40 = y(4.0).toFixed(1);
    const midDt = axis.uniq.length > 2 ? axis.uniq[Math.floor(axis.uniq.length / 2)] : null;

    const ceByDate = new Map(ceBcs.map((p) => [String(p.observed_date_il), p]));
    const vetByDate = new Map(vetPtsAsc.map((v) => [String(v.date), v]));
    const unifiedPts = axis.uniq.map((d) => ({
      date: d,
      ce_bcs: ceByDate.has(d) ? Number(ceByDate.get(d).bcs) : null,
      vet_bcs: vetByDate.has(d) ? Number(vetByDate.get(d).bcs) : null,
    }));

    let activeDisp = selInfo;
    if (!activeDisp) {
      if (ceBcs.length) {
        const last = ceBcs[ceBcs.length - 1];
        activeDisp = { src: 'CattleEye', date: last.observed_date_il, bcs: last.bcs };
      } else if (vetPtsAsc.length) {
        const lastV = vetPtsAsc[vetPtsAsc.length - 1];
        activeDisp = { src: 'וטרינר', date: lastV.date, bcs: lastV.bcs };
      }
    }

    const html = `
      <div data-bce-svg="bcs">
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;background:#fff;border:1px solid #D6DFEA;border-radius:8px;display:block;">
          <rect x="${padL}" y="${y(3.75).toFixed(1)}" width="${pW}" height="${(y(2.75) - y(3.75)).toFixed(1)}" fill="rgba(22,163,74,0.06)" />
          <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + pH}" stroke="#e2e8f0" />
          <line x1="${padL}" y1="${padT + pH}" x2="${W - padR}" y2="${padT + pH}" stroke="#cbd5e1" />
          <line x1="${padL}" y1="${y40}" x2="${W - padR}" y2="${y40}" stroke="#f1f5f9" stroke-width="1" />
          <line x1="${padL}" y1="${y30}" x2="${W - padR}" y2="${y30}" stroke="#e2e8f0" stroke-width="1" stroke-dasharray="3 3" />
          <line x1="${padL}" y1="${y20}" x2="${W - padR}" y2="${y20}" stroke="#f1f5f9" stroke-width="1" />
          <text x="${padL - 4}" y="${padT + 8}" text-anchor="end" font-size="9.5" fill="#d97706">5.0</text>
          <text x="${padL - 4}" y="${Number(y40) + 3}" text-anchor="end" font-size="9" fill="#94a3b8">4.0</text>
          <text x="${padL - 4}" y="${Number(y30) + 3}" text-anchor="end" font-size="9" fill="#64748b">3.0</text>
          <text x="${padL - 4}" y="${Number(y20) + 3}" text-anchor="end" font-size="9" fill="#94a3b8">2.0</text>
          <text x="${padL - 4}" y="${padT + pH}" text-anchor="end" font-size="9.5" fill="#d97706">1.0</text>
          ${cePath ? `<polyline points="${cePath}" fill="none" stroke="#d97706" stroke-width="2.2" />` : ''}
          ${ceBcs.map((p, i) => `
            <circle cx="${axis.xForDate(String(p.observed_date_il)).toFixed(1)}" cy="${y(p.bcs).toFixed(1)}"
              r="3" fill="#d97706" stroke="#fff" stroke-width="1" style="cursor:pointer;" data-bce-bcs-idx="${i}">
              <title>${esc(p.observed_date_il)}: CattleEye BCS ${fmtNum(p.bcs, 2)}</title>
            </circle>`).join('')}
          ${vetPtsAsc.map((v, i) => {
            const cx = axis.xForDate(String(v.date));
            const cy = y(v.bcs);
            const ptsPoly = `${cx.toFixed(1)},${(cy - 5).toFixed(1)} ${(cx + 5).toFixed(1)},${cy.toFixed(1)} ${cx.toFixed(1)},${(cy + 5).toFixed(1)} ${(cx - 5).toFixed(1)},${cy.toFixed(1)}`;
            return `<polygon points="${ptsPoly}" fill="#0f766e" stroke="#fff" stroke-width="1.2" style="cursor:pointer;" data-bce-vet-idx="${i}">
              <title>${esc(v.date)}: וטרינר BCS ${fmtNum(v.bcs, 2)}</title>
            </polygon>`;
          }).join('')}
          <text x="${padL}" y="${H - 5}" font-size="9.5" fill="#64748b">${esc(fmtDateShort(axis.uniq[0]))}</text>
          ${midDt ? `<text x="${padL + pW / 2}" y="${H - 5}" text-anchor="middle" font-size="9.5" fill="#64748b">${esc(fmtDateShort(midDt))}</text>` : ''}
          <text x="${W - padR}" y="${H - 5}" text-anchor="end" font-size="9.5" fill="#64748b">${esc(fmtDateShort(axis.uniq[axis.uniq.length - 1]))}</text>
        </svg>
      </div>
      <div class="bce-legend">
        <span><strong style="color:#d97706;">━━</strong> צ.ג. CattleEye (1.0–5.0)</span>
        <span><strong style="color:#0f766e;">◆</strong> צ.ג. וטרינר</span>
      </div>
      ${activeDisp && !bigMode ? `
        <div class="bce-pt-info">
          <span>📅 <strong>${esc(activeDisp.date)}</strong></span>
          <span>📏 מקור: <strong>${esc(activeDisp.src)}</strong></span>
          <span>צ.ג. (BCS): <strong style="color:${activeDisp.src==='וטרינר' ? '#0f766e' : '#b45309'};">${fmtNum(activeDisp.bcs, 2)}</strong></span>
        </div>` : ''}
    `;
    return {
      html,
      meta: {
        pts: unifiedPts, W, padL, padR, padT, pH,
        xAt: (i) => axis.xForDate(unifiedPts[i].date),
        yFn: y,
      },
    };
  }

  function renderSection(opts) {
    injectCssOnce();
    const host = document.getElementById(opts.containerId);
    if (!host) return;

    const farmId = opts.farmId;
    const farmTag = opts.farmTag;
    const ceSum = opts.summary || null;
    const ceHist = Array.isArray(opts.history) ? opts.history : [];
    const vetBcsHist = Array.isArray(opts.vetBcsHistory) ? opts.vetBcsHistory : [];
    const cowUrl = insightsUrl(farmTag);

    const state = {
      range: opts.defaultRange || 'ALL', // '10' | '14' | '30' | 'ALL'
      view: 'chart', // 'chart' | 'table'
      selMobIdx: null,
      selBcsInfo: null,
    };

    function draw() {
      const ceAsc = [...ceHist].sort((a, b) => String(a.observed_date_il).localeCompare(String(b.observed_date_il)));
      const cePts = state.range === 'ALL' ? ceAsc : ceAsc.slice(-Number(state.range));
      const vetAsc = [...vetBcsHist].sort((a, b) => String(a.date).localeCompare(String(b.date)));
      const minCut = cePts.length ? String(cePts[0].observed_date_il) : '';
      const vetPtsInWin = state.range === 'ALL' ? vetAsc : vetAsc.filter((v) => !minCut || String(v.date) >= minCut);
      const latestVetBcs = vetAsc.length ? vetAsc[vetAsc.length - 1] : null;

      let mobBuilt = null, bcsBuilt = null;
      let bodyHtml = '';
      if (state.view === 'table') {
        const vetMap = new Map(vetAsc.map((v) => [String(v.date), v.bcs]));
        const allDateSet = new Set([
          ...cePts.map((r) => String(r.observed_date_il)),
          ...vetPtsInWin.map((v) => String(v.date)),
        ]);
        const ceMap = new Map(cePts.map((r) => [String(r.observed_date_il), r]));
        const descDates = Array.from(allDateSet).sort().reverse();
        bodyHtml = descDates.length ? `
          <div style="max-height:240px;overflow:auto;border:1px solid #e2e8f0;border-radius:8px;">
            <table style="font-size:12px;width:100%;border-collapse:collapse;">
              <thead><tr><th>תאריך</th><th>צליעה CattleEye</th><th>צ.ג. CattleEye</th><th>צ.ג. וטרינר</th><th>תצפיות</th></tr></thead>
              <tbody>
                ${descDates.map((dt) => {
                  const r = ceMap.get(dt);
                  const vb = vetMap.get(dt);
                  return `<tr>
                    <td>${esc(dt)}</td>
                    <td style="font-weight:800;color:${r ? mobColor(r.mobility_score) : '#64748b'};">${r && r.mobility_score != null ? fmtNum(r.mobility_score, 1) : '—'}</td>
                    <td style="color:#b45309;font-weight:700;">${r && r.bcs != null ? fmtNum(r.bcs, 2) : '—'}</td>
                    <td style="color:#0f766e;font-weight:700;">${vb != null ? fmtNum(vb, 2) : '—'}</td>
                    <td>${r && r.obs_count != null ? esc(r.obs_count) : '—'}</td>
                  </tr>`;
                }).join('')}
              </tbody>
            </table>
          </div>` : '<div style="text-align:center;padding:18px;color:#52627A;font-size:13px;">אין מדידות בטווח זה.</div>';
      } else {
        mobBuilt = renderMobilityChartHtml(cePts, state.selMobIdx, false);
        bcsBuilt = renderBcsChartHtml(cePts, vetPtsInWin, state.selBcsInfo, false);
        bodyHtml = `
          <div class="bce-charts-grid">
            <div class="bce-subchart">
              <div class="bce-subchart-title">
                <span>🦶 גרף צליעה (CattleEye)</span>
                <span style="display:inline-flex;align-items:center;gap:5px;">
                  ${ceSum && ceSum.latest_mobility != null ? `<span class="badge" style="background:#EFF4FA;color:${mobColor(ceSum.latest_mobility)};">${fmtNum(ceSum.latest_mobility, 0)}</span>` : ''}
                  ${cePts.some((p) => p.mobility_score != null) ? `<button type="button" class="milk-tab-btn" data-bce-zoom="mob" title="הגדל גרף">🔍 הגדל</button>` : ''}
                </span>
              </div>
              <div class="${cePts.some((p) => p.mobility_score != null) ? 'bce-zoom-trigger' : ''}" data-bce-zoom-box="mob">${mobBuilt.html}</div>
            </div>
            <div class="bce-subchart">
              <div class="bce-subchart-title">
                <span>📏 גרף ציון גופני (CattleEye + וטרינר)</span>
                <span style="display:inline-flex;align-items:center;gap:5px;">
                  ${ceSum && ceSum.latest_bcs != null ? `<span class="badge" style="background:#FFFBEB;color:#b45309;">${fmtNum(ceSum.latest_bcs, 2)}</span>` : ''}
                  ${(cePts.some((p) => p.bcs != null) || vetPtsInWin.length) ? `<button type="button" class="milk-tab-btn" data-bce-zoom="bcs" title="הגדל גרף">🔍 הגדל</button>` : ''}
                </span>
              </div>
              <div class="${(cePts.some((p) => p.bcs != null) || vetPtsInWin.length) ? 'bce-zoom-trigger' : ''}" data-bce-zoom-box="bcs">${bcsBuilt.html}</div>
            </div>
          </div>`;
      }

      host.innerHTML = `
        <div class="bce-card" id="cattleeyeHistoryCard">
          <div class="bce-hdr">
            <div style="font-weight:800;font-size:14px;color:#1B365D;">
              🦶 CattleEye — צליעה, ציון גופני ווידאו
              ${ceHist.length ? `<span style="font-size:12px;font-weight:600;color:#52627A;">(${ceHist.length} ימים)</span>` : ''}
            </div>
            <div class="bce-hdr-controls">
              ${(ceHist.length || vetPtsInWin.length) ? `
                <button type="button" class="milk-tab-btn ${state.range === '10' ? 'active' : ''}" data-bce-range="10">10י׳</button>
                <button type="button" class="milk-tab-btn ${state.range === '14' ? 'active' : ''}" data-bce-range="14">14י׳</button>
                <button type="button" class="milk-tab-btn ${state.range === '30' ? 'active' : ''}" data-bce-range="30">30י׳</button>
                <button type="button" class="milk-tab-btn ${state.range === 'ALL' ? 'active' : ''}" data-bce-range="ALL">90י׳</button>
                <button type="button" class="milk-tab-btn ${state.view === 'chart' ? 'active' : ''}" data-bce-view="chart">📈 גרפים</button>
                <button type="button" class="milk-tab-btn ${state.view === 'table' ? 'active' : ''}" data-bce-view="table">📋 טבלה</button>
              ` : ''}
              <button type="button" class="bce-btn bce-btn-video" id="bceCardVidBtn">🎬 וידאו אחרון</button>
              <a class="bce-btn bce-btn-ext" href="${esc(cowUrl)}" target="_blank" rel="noopener">🌐 כרטיס ב-CattleEye</a>
              <a class="bce-btn" href="${esc(drillLamenessUrl(farmId))}" target="_blank" rel="noopener">🦶 דוח צליעות</a>
            </div>
          </div>
          ${(ceSum || latestVetBcs) ? `
            <div class="bce-kpis">
              ${ceSum ? `
                <div class="bce-kpi">
                  <div class="k-lbl">צליעה אחרונה (${esc(ceSum.latest_date)})</div>
                  <div class="k-val" style="color:${mobColor(ceSum.latest_mobility)};">
                    ${ceSum.latest_mobility != null ? fmtNum(ceSum.latest_mobility, 0) : '—'}
                    ${ceSum.trend_3d != null ? `<span style="font-size:11.5px;font-weight:700;"> (${ceSum.trend_3d > 0 ? '+' : ''}${fmtNum(ceSum.trend_3d, 1)} ב־3י׳)</span>` : ''}
                  </div>
                </div>
                <div class="bce-kpi">
                  <div class="k-lbl">זינוק 4 ימים</div>
                  <div class="k-val" style="color:${(ceSum.rise_4d ?? 0) >= 10 ? '#b91c1c' : '#1B365D'};">
                    ${ceSum.rise_4d != null ? `${ceSum.rise_4d > 0 ? '+' : ''}${fmtNum(ceSum.rise_4d, 1)}` : '—'}
                  </div>
                </div>
                <div class="bce-kpi">
                  <div class="k-lbl">צ.ג. CattleEye (BCS)</div>
                  <div class="k-val" style="color:#b45309;">
                    ${ceSum.latest_bcs != null ? fmtNum(ceSum.latest_bcs, 2) : '—'}
                    ${ceSum.bcs_delta_3d != null ? `<span style="font-size:11.5px;color:#52627A;"> (${ceSum.bcs_delta_3d > 0 ? '+' : ''}${fmtNum(ceSum.bcs_delta_3d, 2)})</span>` : ''}
                  </div>
                </div>
              ` : ''}
              ${latestVetBcs ? `
                <div class="bce-kpi">
                  <div class="k-lbl">צ.ג. וטרינר (${esc(latestVetBcs.date)})</div>
                  <div class="k-val" style="color:#0f766e;">${fmtNum(latestVetBcs.bcs, 2)}</div>
                </div>` : ''}
            </div>` : ''}
          ${bodyHtml}
        </div>
      `;

      host.querySelector('#bceCardVidBtn')?.addEventListener('click', () => openVideo(farmId, farmTag));
      host.querySelectorAll('[data-bce-range]').forEach((b) => {
        b.addEventListener('click', () => {
          state.range = b.getAttribute('data-bce-range');
          state.selMobIdx = null;
          state.selBcsInfo = null;
          draw();
        });
      });
      host.querySelectorAll('[data-bce-view]').forEach((b) => {
        b.addEventListener('click', () => { state.view = b.getAttribute('data-bce-view'); draw(); });
      });
      const mobFiltered = cePts.filter((p) => p.mobility_score != null);
      host.querySelectorAll('[data-bce-mob-idx]').forEach((dot) => {
        dot.addEventListener('click', () => { state.selMobIdx = Number(dot.getAttribute('data-bce-mob-idx')); draw(); });
      });
      const bcsFiltered = cePts.filter((p) => p.bcs != null);
      host.querySelectorAll('[data-bce-bcs-idx]').forEach((dot) => {
        dot.addEventListener('click', () => {
          const p = bcsFiltered[Number(dot.getAttribute('data-bce-bcs-idx'))];
          if (p) { state.selBcsInfo = { src: 'CattleEye', date: p.observed_date_il, bcs: p.bcs }; draw(); }
        });
      });
      host.querySelectorAll('[data-bce-vet-idx]').forEach((dot) => {
        dot.addEventListener('click', (ev) => {
          ev.stopPropagation();
          const v = vetPtsInWin[Number(dot.getAttribute('data-bce-vet-idx'))];
          if (v) { state.selBcsInfo = { src: 'וטרינר', date: v.date, bcs: v.bcs }; draw(); }
        });
      });
      const openChartZoom = (kind) => {
        const ck = global.BakaiChartKit;
        const bg = ck ? ck.ensureZoomModal() : ensureVideoModal();
        if (!ck) bg.querySelector('.bce-modal-card')?.classList.add('bce-zoom-modal-card');
        const title = bg.querySelector('#bckZoomTitle') || bg.querySelector('#bceVidTitle');
        const body = bg.querySelector('#bckZoomBody') || bg.querySelector('#bceVidBody');
        title.textContent = kind === 'mob'
          ? `🦶 גרף צליעה מוגדל (CattleEye) · פרה #${farmTag}`
          : `📏 גרף ציון גופני מוגדל · פרה #${farmTag}`;

        const zmSt = { range: state.range, zoomStartIdx: null, zoomEndIdx: null };
        const renderZoom = () => {
          const baseCePts = zmSt.range === 'ALL' ? ceAsc : ceAsc.slice(-Number(zmSt.range));
          const sliced = ck ? ck.getZoomedSlice(baseCePts, zmSt) : { pts: baseCePts, offset: 0 };
          const zCePts = sliced.pts;
          const zMinCut = zCePts.length ? String(zCePts[0].observed_date_il) : '';
          const zMaxCut = zCePts.length ? String(zCePts[zCePts.length - 1].observed_date_il) : '';
          const zVetPts = vetAsc.filter((v) => (!zMinCut || String(v.date) >= zMinCut) && (!zmSt.zoomStartIdx || !zMaxCut || String(v.date) <= zMaxCut));
          const built = kind === 'mob'
            ? renderMobilityChartHtml(zCePts, state.selMobIdx, true)
            : renderBcsChartHtml(zCePts, zVetPts, state.selBcsInfo, true);

          body.innerHTML = `
            <div style="display:flex;gap:5px;flex-wrap:wrap;margin-bottom:10px;align-items:center;justify-content:space-between;">
              <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
                <button type="button" class="milk-tab-btn ${zmSt.range==='10'?'active':''}" data-zr="10">10י׳</button>
                <button type="button" class="milk-tab-btn ${zmSt.range==='14'?'active':''}" data-zr="14">14י׳</button>
                <button type="button" class="milk-tab-btn ${zmSt.range==='30'?'active':''}" data-zr="30">30י׳</button>
                <button type="button" class="milk-tab-btn ${zmSt.range==='ALL'?'active':''}" data-zr="ALL">90י׳ / הכל</button>
              </div>
              <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
                <button type="button" class="bck-btn" id="bceZmIn" title="התקרב">➕ זום</button>
                <button type="button" class="bck-btn" id="bceZmOut" title="התרחק">➖ התרחק</button>
                <button type="button" class="bck-btn" id="bceZmPanL" title="אחורה בזמן">▶</button>
                <button type="button" class="bck-btn" id="bceZmPanR" title="קדימה בזמן">◀</button>
                ${zmSt.zoomStartIdx != null ? '<button type="button" class="bck-btn" id="bceZmReset">↺ איפוס</button>' : ''}
              </div>
            </div>
            <div>${built.html}</div>
            <div class="bck-readout" id="bceZmReadout">הזז סמן על הגרף להצגת ערכים (או גרור לסימון טווח זום)</div>`;

          body.querySelectorAll('[data-zr]').forEach((b) => {
            b.addEventListener('click', () => { zmSt.range = b.getAttribute('data-zr'); zmSt.zoomStartIdx = null; zmSt.zoomEndIdx = null; renderZoom(); });
          });
          body.querySelector('#bceZmIn')?.addEventListener('click', () => { if (ck) { ck.zoomSliceBy(baseCePts, zmSt, 0.65, 0.5); renderZoom(); } });
          body.querySelector('#bceZmOut')?.addEventListener('click', () => { if (ck) { ck.zoomSliceBy(baseCePts, zmSt, 1.5, 0.5); renderZoom(); } });
          body.querySelector('#bceZmPanL')?.addEventListener('click', () => { if (ck) { ck.panSliceBy(baseCePts, zmSt, -1); renderZoom(); } });
          body.querySelector('#bceZmPanR')?.addEventListener('click', () => { if (ck) { ck.panSliceBy(baseCePts, zmSt, 1); renderZoom(); } });
          body.querySelector('#bceZmReset')?.addEventListener('click', () => { zmSt.zoomStartIdx = null; zmSt.zoomEndIdx = null; renderZoom(); });

          const svgWrap = body.querySelector(`[data-bce-svg="${kind}"]`);
          const readoutEl = body.querySelector('#bceZmReadout');
          if (ck && svgWrap && built.meta) {
            const m = built.meta;
            ck.attachInteractiveChart({
              wrapEl: svgWrap, points: m.pts, xAtIdx: m.xAt,
              padL: m.padL, padR: m.padR, padT: m.padT, pH: m.pH, W: m.W,
              isModal: true, readoutEl,
              ignoreSelector: '[data-bce-mob-idx],[data-bce-bcs-idx],[data-bce-vet-idx]',
              getMarkers: kind === 'mob'
                ? (pt) => [pt.mobility_score != null ? { y: m.yFn(pt.mobility_score), color: mobColor(pt.mobility_score) } : null]
                : (pt) => [pt.ce_bcs != null ? { y: m.yFn(pt.ce_bcs), color: '#d97706' } : null, pt.vet_bcs != null ? { y: m.yFn(pt.vet_bcs), color: '#0f766e' } : null],
              formatTooltipHtml: kind === 'mob'
                ? (pt) => `<div><strong>📅 ${esc(pt.observed_date_il)}</strong></div><div>צליעה: <strong>${fmtNum(pt.mobility_score, 1)}</strong> (${esc(mobLabel(pt.mobility_score))})</div>`
                : (pt) => `<div><strong>📅 ${esc(pt.date)}</strong></div>${pt.ce_bcs != null ? `<div>CattleEye: <strong>${fmtNum(pt.ce_bcs, 2)}</strong></div>` : ''}${pt.vet_bcs != null ? `<div>וטרינר: <strong>${fmtNum(pt.vet_bcs, 2)}</strong></div>` : ''}`,
              formatReadoutHtml: kind === 'mob'
                ? (pt) => `<span>📅 <strong>${esc(pt.observed_date_il)}</strong></span><span>🦶 צליעה: <strong style="color:${mobColor(pt.mobility_score)};">${fmtNum(pt.mobility_score, 1)}</strong> (${esc(mobLabel(pt.mobility_score))})</span>`
                : (pt) => `<span>📅 <strong>${esc(pt.date)}</strong></span>${pt.ce_bcs != null ? `<span>CattleEye: <strong style="color:#d97706;">${fmtNum(pt.ce_bcs, 2)}</strong></span>` : ''}${pt.vet_bcs != null ? `<span>וטרינר: <strong style="color:#0f766e;">${fmtNum(pt.vet_bcs, 2)}</strong></span>` : ''}`,
              onDragZoom: (i1, i2) => { zmSt.zoomStartIdx = sliced.offset + i1; zmSt.zoomEndIdx = sliced.offset + i2; renderZoom(); },
              onWheelZoom: (factor, ratio) => { ck.zoomSliceBy(baseCePts, zmSt, factor, ratio); renderZoom(); },
            });
          }
          body.querySelectorAll('[data-bce-mob-idx]').forEach((d) => {
            d.addEventListener('click', () => { state.selMobIdx = Number(d.getAttribute('data-bce-mob-idx')); renderZoom(); });
          });
          const zBcsPts = zCePts.filter((p) => p.bcs != null);
          body.querySelectorAll('[data-bce-bcs-idx]').forEach((d) => {
            d.addEventListener('click', () => {
              const p = zBcsPts[Number(d.getAttribute('data-bce-bcs-idx'))];
              if (p) { state.selBcsInfo = { src: 'CattleEye', date: p.observed_date_il, bcs: p.bcs }; renderZoom(); }
            });
          });
          body.querySelectorAll('[data-bce-vet-idx]').forEach((d) => {
            d.addEventListener('click', () => {
              const v = zVetPts[Number(d.getAttribute('data-bce-vet-idx'))];
              if (v) { state.selBcsInfo = { src: 'וטרינר', date: v.date, bcs: v.bcs }; renderZoom(); }
            });
          });
        };
        renderZoom();
        bg.classList.add('open');
      };

      const ck = global.BakaiChartKit;
      if (ck && mobBuilt && mobBuilt.meta) {
        const m = mobBuilt.meta;
        const w = host.querySelector('[data-bce-svg="mob"]');
        if (w) ck.attachInteractiveChart({
          wrapEl: w, points: m.pts, xAtIdx: m.xAt, padL: m.padL, padR: m.padR, padT: m.padT, pH: m.pH, W: m.W,
          isModal: false, ignoreSelector: '[data-bce-mob-idx]',
          getMarkers: (pt) => [pt.mobility_score != null ? { y: m.yFn(pt.mobility_score), color: mobColor(pt.mobility_score) } : null],
          formatTooltipHtml: (pt) => `<div><strong>📅 ${esc(pt.observed_date_il)}</strong></div><div>צליעה: <strong>${fmtNum(pt.mobility_score, 1)}</strong> (${esc(mobLabel(pt.mobility_score))})</div>`,
          onOpenZoom: () => openChartZoom('mob'),
        });
      }
      if (ck && bcsBuilt && bcsBuilt.meta) {
        const m = bcsBuilt.meta;
        const w = host.querySelector('[data-bce-svg="bcs"]');
        if (w) ck.attachInteractiveChart({
          wrapEl: w, points: m.pts, xAtIdx: m.xAt, padL: m.padL, padR: m.padR, padT: m.padT, pH: m.pH, W: m.W,
          isModal: false, ignoreSelector: '[data-bce-bcs-idx],[data-bce-vet-idx]',
          getMarkers: (pt) => [pt.ce_bcs != null ? { y: m.yFn(pt.ce_bcs), color: '#d97706' } : null, pt.vet_bcs != null ? { y: m.yFn(pt.vet_bcs), color: '#0f766e' } : null],
          formatTooltipHtml: (pt) => `<div><strong>📅 ${esc(pt.date)}</strong></div>${pt.ce_bcs != null ? `<div>CattleEye: <strong>${fmtNum(pt.ce_bcs, 2)}</strong></div>` : ''}${pt.vet_bcs != null ? `<div>וטרינר: <strong>${fmtNum(pt.vet_bcs, 2)}</strong></div>` : ''}`,
          onOpenZoom: () => openChartZoom('bcs'),
        });
      }
      host.querySelectorAll('[data-bce-zoom]').forEach((btn) => {
        btn.addEventListener('click', (ev) => { ev.stopPropagation(); openChartZoom(btn.getAttribute('data-bce-zoom')); });
      });
      if (!ck) {
        host.querySelectorAll('[data-bce-zoom-box]').forEach((box) => {
          box.addEventListener('click', (ev) => {
            if (ev.target && ev.target.closest && ev.target.closest('[data-bce-mob-idx],[data-bce-bcs-idx],[data-bce-vet-idx]')) return;
            openChartZoom(box.getAttribute('data-bce-zoom-box'));
          });
        });
      }
      void mobFiltered;
    }

    draw();
  }

  global.BakaiCattleEye = { insightsUrl, renderTopBarLinks, renderSection, openVideo };
})(window);
