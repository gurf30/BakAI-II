/**
 * BakAI-II Shared CattleEye Card:
 * - External CattleEye Insights link + BakAI-II Lameness Drilldown link
 * - Live CattleEye video modal + direct signed MP4 link
 * - Interactive SVG dual-axis history chart (Mobility 0-100 + BCS 1-5) & daily table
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
      .bce-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px; margin-bottom: 8px; }
      .bce-kpi {
        background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 9px; padding: 7px 10px;
      }
      .bce-kpi .k-lbl { font-size: 11px; color: #52627A; font-weight: 700; }
      .bce-kpi .k-val { font-size: 16px; font-weight: 900; margin-top: 2px; }
      .bce-legend { display: flex; flex-wrap: wrap; gap: 10px; font-size: 11px; color: #52627A; margin-top: 5px; align-items: center; }
      .bce-pt-info {
        margin-top: 6px; padding: 6px 9px; border-radius: 8px; background: #EFF4FA;
        border: 1px solid #D6DFEA; font-size: 12px; color: #1B365D; display: flex; flex-wrap: wrap; gap: 10px;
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

  function insightsUrl() {
    return 'https://insights.cattleeye.app/';
  }

  function drillLamenessUrl(farmId) {
    return `/api/farms/${encodeURIComponent(farmId)}/reports/drilldown?metric=cattleeye_lameness`;
  }

  function renderTopBarLinks(farmId, farmTag) {
    injectCssOnce();
    return `<span class="bce-links-bar">
      <button type="button" class="bce-btn bce-btn-video" onclick="window.BakaiCattleEye.openVideo('${esc(farmId)}','${esc(farmTag)}')">🎬 וידאו CattleEye</button>
      <a class="bce-btn" href="${esc(drillLamenessUrl(farmId))}" target="_blank" rel="noopener">🦶 דוח צליעות</a>
      <a class="bce-btn bce-btn-ext" href="${insightsUrl()}" target="_blank" rel="noopener">🌐 קאטלאיי</a>
    </span>`;
  }

  function mobColor(v) {
    if (v === null || v === undefined) return '#1B365D';
    if (Number(v) >= 75) return '#b91c1c';
    if (Number(v) >= 60) return '#b45309';
    return '#1B365D';
  }

  function mobLabel(v) {
    if (v === null || v === undefined) return '';
    if (Number(v) >= 75) return 'חריגה גבוהה';
    if (Number(v) >= 60) return 'מעקב';
    return 'תקין';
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
          <strong id="bceVidTitle" style="font-size:15px;color:#1B365D;">🎬 סרטון CattleEye</strong>
          <button type="button" class="bce-btn" id="bceVidCloseBtn">✕ סגור</button>
        </div>
        <div id="bceVidBody"></div>
      </div>
    `;
    bg.addEventListener('click', (e) => { if (e.target === bg) bg.classList.remove('open'); });
    bg.querySelector('#bceVidCloseBtn').addEventListener('click', () => {
      const vid = bg.querySelector('video');
      if (vid) try { vid.pause(); } catch {}
      bg.classList.remove('open');
    });
    document.body.appendChild(bg);
    return bg;
  }

  async function openVideo(farmId, farmTag) {
    const bg = ensureVideoModal();
    const title = bg.querySelector('#bceVidTitle');
    const body = bg.querySelector('#bceVidBody');
    title.textContent = `🎬 סרטון CattleEye · פרה #${farmTag}`;
    body.innerHTML = `
      <div style="text-align:center;padding:28px 10px;color:#52627A;font-weight:700;">
        ⏳ שולף קישור וידאו מ-CattleEye עבור פרה #${esc(farmTag)}...
      </div>`;
    bg.classList.add('open');
    try {
      const resp = await fetch(
        `/api/farms/${encodeURIComponent(farmId)}/animals/${encodeURIComponent(farmTag)}/cattleeye-video`,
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
        <video controls autoplay playsinline preload="metadata"
          style="width:100%;max-height:62vh;border-radius:10px;background:#0f172a;display:block;"
          src="${esc(res.video_url)}"></video>
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;margin-top:10px;">
          <span style="font-size:12px;color:#52627A;">רפת CattleEye: <strong>${esc(res.farm || '')}</strong> · פרה #${esc(res.cow_id || farmTag)}</span>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <a class="bce-btn bce-btn-video" href="${esc(res.video_url)}" target="_blank" rel="noopener">↗ פתח וידאו בחלון חדש</a>
            <a class="bce-btn bce-btn-ext" href="${insightsUrl()}" target="_blank" rel="noopener">🌐 פורטל CattleEye</a>
          </div>
        </div>`;
    } catch (err) {
      body.innerHTML = `
        <div style="padding:16px;border-radius:10px;background:#fef2f2;border:1px solid #fecaca;color:#b91c1c;font-size:13px;font-weight:700;">
          לא ניתן לטעון כרגע את סרטון הווידאו לפרה #${esc(farmTag)}: ${esc(err.message || '')}
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;">
          <a class="bce-btn bce-btn-ext" href="${insightsUrl()}" target="_blank" rel="noopener">🌐 פתח פורטל CattleEye</a>
          <a class="bce-btn" href="${esc(drillLamenessUrl(farmId))}" target="_blank" rel="noopener">🦶 דוח צליעות במערכת</a>
        </div>`;
    }
  }

  function renderSection(opts) {
    injectCssOnce();
    const host = document.getElementById(opts.containerId);
    if (!host) return;

    const farmId = opts.farmId;
    const farmTag = opts.farmTag;
    const ceSum = opts.summary || null;
    const ceHist = Array.isArray(opts.history) ? opts.history : [];

    const state = {
      range: 'ALL', // '14', '30', 'ALL'
      view: 'chart', // 'chart' | 'table'
      selectedIdx: null,
    };

    function draw() {
      const asc = [...ceHist].sort((a, b) => String(a.observed_date_il).localeCompare(String(b.observed_date_il)));
      const pts = state.range === 'ALL' ? asc : asc.slice(-Number(state.range));
      const latestPt = pts.length ? pts[pts.length - 1] : null;
      const selPt = (state.selectedIdx !== null && pts[state.selectedIdx]) ? pts[state.selectedIdx] : latestPt;

      let visualHtml = '';
      if (!ceHist.length) {
        visualHtml = `<div style="text-align:center;padding:18px;color:#52627A;font-size:13px;">
          אין נתוני היסטוריה של CattleEye לפרה זו ב־90 הימים האחרונים.
        </div>`;
      } else if (state.view === 'table') {
        const desc = [...pts].reverse();
        visualHtml = `
          <div style="max-height:220px;overflow:auto;border:1px solid #e2e8f0;border-radius:8px;">
            <table style="font-size:12px;width:100%;border-collapse:collapse;">
              <thead><tr><th>תאריך</th><th>ציון צליעה (0–100)</th><th>צ.ג. (BCS)</th><th>תצפיות</th></tr></thead>
              <tbody>
                ${desc.map((r) => `<tr>
                  <td>${esc(r.observed_date_il)}</td>
                  <td style="font-weight:800;color:${mobColor(r.mobility_score)};">${r.mobility_score != null ? fmtNum(r.mobility_score, 1) : '—'}</td>
                  <td>${r.bcs != null ? fmtNum(r.bcs, 2) : '—'}</td>
                  <td>${esc(r.obs_count ?? '—')}</td>
                </tr>`).join('')}
              </tbody>
            </table>
          </div>`;
      } else {
        const W = 600, H = 200, padL = 34, padR = 34, padT = 18, padB = 24;
        const pW = W - padL - padR, pH = H - padT - padB;
        const x = (i) => pts.length <= 1 ? padL + pW / 2 : padL + (i / (pts.length - 1)) * pW;
        const yMob = (v) => padT + pH - (Math.max(0, Math.min(100, Number(v))) / 100) * pH;
        const yBcs = (v) => padT + pH - ((Math.max(1, Math.min(5, Number(v))) - 1) / 4) * pH;

        const mobPathPts = pts.map((p, i) => p.mobility_score != null ? `${x(i).toFixed(1)},${yMob(p.mobility_score).toFixed(1)}` : null).filter(Boolean).join(' ');
        const bcsPathPts = pts.map((p, i) => p.bcs != null ? `${x(i).toFixed(1)},${yBcs(p.bcs).toFixed(1)}` : null).filter(Boolean).join(' ');

        const y75 = yMob(75).toFixed(1);
        const y60 = yMob(60).toFixed(1);
        const midPt = pts.length > 2 ? pts[Math.floor(pts.length / 2)] : null;

        visualHtml = `
          <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;background:#fff;border:1px solid #D6DFEA;border-radius:9px;display:block;">
            <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + pH}" stroke="#e2e8f0" />
            <line x1="${W - padR}" y1="${padT}" x2="${W - padR}" y2="${padT + pH}" stroke="#e2e8f0" />
            <line x1="${padL}" y1="${padT + pH}" x2="${W - padR}" y2="${padT + pH}" stroke="#cbd5e1" />
            <line x1="${padL}" y1="${y75}" x2="${W - padR}" y2="${y75}" stroke="#fca5a5" stroke-width="1" stroke-dasharray="4 3" />
            <line x1="${padL}" y1="${y60}" x2="${W - padR}" y2="${y60}" stroke="#fcd34d" stroke-width="1" stroke-dasharray="4 3" />
            <text x="${padL - 4}" y="${padT + 8}" text-anchor="end" font-size="9.5" fill="#1B365D">100</text>
            <text x="${padL - 4}" y="${Number(y75) + 3}" text-anchor="end" font-size="9" fill="#b91c1c">75</text>
            <text x="${padL - 4}" y="${Number(y60) + 3}" text-anchor="end" font-size="9" fill="#b45309">60</text>
            <text x="${padL - 4}" y="${padT + pH}" text-anchor="end" font-size="9.5" fill="#64748b">0</text>
            <text x="${W - padR + 4}" y="${padT + 8}" font-size="9.5" fill="#d97706">5.0</text>
            <text x="${W - padR + 4}" y="${padT + pH / 2 + 3}" font-size="9.5" fill="#d97706">3.0</text>
            <text x="${W - padR + 4}" y="${padT + pH}" font-size="9.5" fill="#d97706">1.0</text>

            ${mobPathPts ? `<polyline points="${mobPathPts}" fill="none" stroke="#1B365D" stroke-width="2.2" />` : ''}
            ${bcsPathPts ? `<polyline points="${bcsPathPts}" fill="none" stroke="#d97706" stroke-width="1.8" stroke-dasharray="5 3" />` : ''}

            ${pts.map((p, i) => {
              const cx = x(i).toFixed(1);
              const mobDot = p.mobility_score != null
                ? `<circle cx="${cx}" cy="${yMob(p.mobility_score).toFixed(1)}" r="${selPt === p ? 5 : 3}" fill="${mobColor(p.mobility_score)}" stroke="#fff" stroke-width="1" style="cursor:pointer;" data-bce-idx="${i}"><title>${esc(p.observed_date_il)}: ניידות ${fmtNum(p.mobility_score,1)}${p.bcs!=null ? ' · BCS ' + fmtNum(p.bcs,2) : ''}</title></circle>`
                : '';
              const bcsDot = p.bcs != null
                ? `<circle cx="${cx}" cy="${yBcs(p.bcs).toFixed(1)}" r="2.5" fill="#d97706" style="cursor:pointer;" data-bce-idx="${i}"><title>${esc(p.observed_date_il)}: BCS ${fmtNum(p.bcs,2)}</title></circle>`
                : '';
              return mobDot + bcsDot;
            }).join('')}

            <text x="${padL}" y="${H - 6}" font-size="10" fill="#64748b">${esc(fmtDateShort(pts[0].observed_date_il))}</text>
            ${midPt ? `<text x="${padL + pW / 2}" y="${H - 6}" text-anchor="middle" font-size="10" fill="#64748b">${esc(fmtDateShort(midPt.observed_date_il))}</text>` : ''}
            <text x="${W - padR}" y="${H - 6}" text-anchor="end" font-size="10" fill="#64748b">${esc(fmtDateShort(pts[pts.length - 1].observed_date_il))}</text>
          </svg>
          <div class="bce-legend">
            <span><strong style="color:#1B365D;">━━</strong> ציון צליעה / ניידות (0–100, שמאל)</span>
            <span><strong style="color:#d97706;">- -</strong> צ.ג. CattleEye (1.0–5.0, ימין)</span>
            <span><strong style="color:#b45309;">⋯ 60</strong> מעקב · <strong style="color:#b91c1c;">⋯ 75</strong> חריגה</span>
          </div>
          ${selPt ? `
            <div class="bce-pt-info">
              <span>📅 <strong>${esc(selPt.observed_date_il)}</strong></span>
              <span>🦶 ציון צליעה: <strong style="color:${mobColor(selPt.mobility_score)};">${selPt.mobility_score != null ? fmtNum(selPt.mobility_score, 1) : '—'}</strong> ${selPt.mobility_score != null ? `(${esc(mobLabel(selPt.mobility_score))})` : ''}</span>
              <span>📏 צ.ג. (BCS): <strong>${selPt.bcs != null ? fmtNum(selPt.bcs, 2) : '—'}</strong></span>
              ${selPt.obs_count != null ? `<span>👁️ ${esc(selPt.obs_count)} תצפיות</span>` : ''}
            </div>` : ''}
        `;
      }

      host.innerHTML = `
        <div class="bce-card" id="cattleeyeHistoryCard">
          <div class="bce-hdr">
            <div style="font-weight:800;font-size:14px;color:#1B365D;">
              🦶 CattleEye — צליעה, צ.ג. והיסטוריה ${ceHist.length ? `<span style="font-size:12px;font-weight:600;color:#52627A;">(${ceHist.length} ימים)</span>` : ''}
            </div>
            <div class="bce-hdr-controls">
              ${ceHist.length ? `
                <button type="button" class="milk-tab-btn ${state.range === '14' ? 'active' : ''}" data-bce-range="14">14י׳</button>
                <button type="button" class="milk-tab-btn ${state.range === '30' ? 'active' : ''}" data-bce-range="30">30י׳</button>
                <button type="button" class="milk-tab-btn ${state.range === 'ALL' ? 'active' : ''}" data-bce-range="ALL">90י׳</button>
                <button type="button" class="milk-tab-btn ${state.view === 'chart' ? 'active' : ''}" data-bce-view="chart">📈 גרף</button>
                <button type="button" class="milk-tab-btn ${state.view === 'table' ? 'active' : ''}" data-bce-view="table">📋 טבלה</button>
              ` : ''}
              <button type="button" class="bce-btn bce-btn-video" id="bceCardVidBtn">🎬 סרטון וידאו</button>
              <a class="bce-btn" href="${esc(drillLamenessUrl(farmId))}" target="_blank" rel="noopener">🦶 דוח צליעות</a>
              <a class="bce-btn bce-btn-ext" href="${insightsUrl()}" target="_blank" rel="noopener">🌐 קאטלאיי</a>
            </div>
          </div>
          ${ceSum ? `
            <div class="bce-kpis">
              <div class="bce-kpi">
                <div class="k-lbl">ציון צליעה אחרון (${esc(ceSum.latest_date)})</div>
                <div class="k-val" style="color:${mobColor(ceSum.latest_mobility)};">
                  ${ceSum.latest_mobility != null ? fmtNum(ceSum.latest_mobility, 0) : '—'}
                  ${ceSum.trend_3d != null ? `<span style="font-size:12px;font-weight:700;"> (${ceSum.trend_3d > 0 ? '+' : ''}${fmtNum(ceSum.trend_3d, 1)} ב־3י׳)</span>` : ''}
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
                <div class="k-val">
                  ${ceSum.latest_bcs != null ? fmtNum(ceSum.latest_bcs, 2) : '—'}
                  ${ceSum.bcs_delta_3d != null ? `<span style="font-size:12px;color:#52627A;"> (${ceSum.bcs_delta_3d > 0 ? '+' : ''}${fmtNum(ceSum.bcs_delta_3d, 2)})</span>` : ''}
                </div>
              </div>
            </div>` : ''}
          ${visualHtml}
        </div>
      `;

      host.querySelector('#bceCardVidBtn')?.addEventListener('click', () => openVideo(farmId, farmTag));
      host.querySelectorAll('[data-bce-range]').forEach((b) => {
        b.addEventListener('click', () => { state.range = b.getAttribute('data-bce-range'); state.selectedIdx = null; draw(); });
      });
      host.querySelectorAll('[data-bce-view]').forEach((b) => {
        b.addEventListener('click', () => { state.view = b.getAttribute('data-bce-view'); draw(); });
      });
      host.querySelectorAll('[data-bce-idx]').forEach((dot) => {
        dot.addEventListener('click', () => { state.selectedIdx = Number(dot.getAttribute('data-bce-idx')); draw(); });
      });
    }

    draw();
  }

  global.BakaiCattleEye = { renderTopBarLinks, renderSection, openVideo };
})(window);
