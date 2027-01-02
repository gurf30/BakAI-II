/* BakAI-II Reusable Contextual In-App Chat Drawer (Stage 1: CowCard + Insem, extensible to all apps)
 * Single shared engine (chat_engine_v2) + live app_context + ui_actions auto-refresh + voice dictation.
 */
(function (global) {
  'use strict';

  let _cfg = null;
  let _open = false;
  let _sending = false;
  let _abortCtrl = null;
  let _userStopped = false;
  let _messages = []; // local view cache [{role, content, actions}]

  function isTouchMobile() {
    try { if (global.matchMedia && global.matchMedia('(pointer: coarse)').matches) return true; } catch (_) {}
    return /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '');
  }

  function applyBacPlaceholder() {
    const inp = document.getElementById('bacInput');
    if (!inp) return;
    const lp = getSelectedLang();
    if (lp === 'en') { inp.placeholder = 'Ask BakAI...'; inp.dir = 'ltr'; }
    else if (lp === 'th') { inp.placeholder = 'ถาม BakAI...'; inp.dir = 'ltr'; }
    else if (lp === 'ml') { inp.placeholder = 'BakAI-യോട് ചോദിക്കുക...'; inp.dir = 'ltr'; }
    else { inp.placeholder = 'שאל את בקאי...'; inp.dir = 'rtl'; }
  }

  function setBacSendStopMode(active) {
    const btn = document.getElementById('bacSendBtn');
    if (!btn) return;
    if (active) {
      btn.disabled = false;
      btn.textContent = '■';
      btn.title = 'עצור עיבוד';
      btn.style.background = '#DC2626';
      btn.style.borderColor = '#DC2626';
    } else {
      btn.disabled = false;
      btn.textContent = 'שלח';
      btn.title = 'שלח';
      btn.style.background = '';
      btn.style.borderColor = '';
    }
  }

  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function isEmbeddedOrShare() {
    try {
      const qs = new URLSearchParams(window.location.search);
      if (qs.get('share') || qs.get('vet_share') || qs.get('embed') === '1') return true;
      if (window.top && window.top !== window.self) return true;
    } catch (_) {}
    return false;
  }

  function defaultAuthHeaders(extra) {
    const h = { ...(extra || {}) };
    const tok = localStorage.getItem('bakai_session_token') || '';
    if (tok && !h.Authorization) h.Authorization = 'Bearer ' + tok;
    return h;
  }

  function getFarmId() {
    if (_cfg && typeof _cfg.getFarmId === 'function') return String(_cfg.getFarmId() || '0320013');
    return localStorage.getItem('bakai_active_farm') || '0320013';
  }

  function getAuthHeaders(extra) {
    if (_cfg && typeof _cfg.getAuthHeaders === 'function') return _cfg.getAuthHeaders(extra || {});
    return defaultAuthHeaders(extra);
  }

  function sessKey() {
    const app = (_cfg && _cfg.app) || 'app';
    return `bakai_appchat_sess_${getFarmId()}_${app}`;
  }

  function getSessionId() {
    return localStorage.getItem(sessKey()) || '';
  }

  function setSessionId(id) {
    if (id) localStorage.setItem(sessKey(), id);
    else localStorage.removeItem(sessKey());
  }

  function formatInlineMd(text) {
    let s = esc(text);
    s = s.replace(/\[([^\]]+)\]\(((?:\/|https?:\/\/)[^)\s]+)\)/g, (_, lbl, url) => {
      if (url.includes('/cattleeye-video/play')) {
        return `<div class="bac-dyk-vid" data-bac-lazy-vid="${url}" data-bac-lazy-lbl="${lbl}" style="max-width:320px;margin:6px 0;"><button type="button" style="display:flex;width:100%;align-items:center;justify-content:space-between;gap:8px;padding:9px 11px;border:none;background:#0F172A;color:#F8FAFC;font-size:12.5px;font-weight:800;cursor:pointer;font-family:inherit;text-align:right;"><span>${lbl}</span><span style="background:#2563EB;color:#fff;border-radius:999px;padding:2px 9px;font-size:11px;">▶️ נגן</span></button></div>`;
      }
      return `<a class="bac-link" href="${url}" target="_blank" rel="noopener">${lbl}</a>`;
    });
    s = s.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/`([^`]+)`/g, '<code class="bac-code">$1</code>');
    s = s.replace(/(^|[^&;\w])#(\d{2,6})\b/g, '$1<button type="button" class="bac-cow-chip" data-cow-tag="$2">#$2</button>');
    return s;
  }

  function renderMd(text) {
    const lines = String(text || '').split('\n');
    let html = '';
    let inTable = false;
    let inList = false;
    for (const rawLine of lines) {
      const t = rawLine.trim();
      if (t.startsWith('|') && t.endsWith('|')) {
        if (inList) { html += '</ul>'; inList = false; }
        const cells = t.slice(1, -1).split('|').map(c => c.trim());
        if (cells.every(c => /^[:\-]+$/.test(c))) continue;
        if (!inTable) {
          html += '<div class="bac-tbl-wrap"><table class="bac-tbl"><thead><tr>' +
            cells.map(c => `<th>${formatInlineMd(c)}</th>`).join('') +
            '</tr></thead><tbody>';
          inTable = true;
        } else {
          html += '<tr>' + cells.map(c => `<td>${formatInlineMd(c)}</td>`).join('') + '</tr>';
        }
      } else {
        if (inTable) { html += '</tbody></table></div>'; inTable = false; }
        if (/^[-*•]\s+/.test(t)) {
          if (!inList) { html += '<ul class="bac-list">'; inList = true; }
          html += `<li>${formatInlineMd(t.replace(/^[-*•]\s+/, ''))}</li>`;
        } else {
          if (inList) { html += '</ul>'; inList = false; }
          if (/^#{1,3}\s+/.test(t)) {
            html += `<div class="bac-h">${formatInlineMd(t.replace(/^#{1,3}\s+/, ''))}</div>`;
          } else if (t) {
            html += `<p class="bac-p">${formatInlineMd(t)}</p>`;
          }
        }
      }
    }
    if (inList) html += '</ul>';
    if (inTable) html += '</tbody></table></div>';
    return html || `<p class="bac-p">${formatInlineMd(text)}</p>`;
  }

  function injectStyles() {
    if (document.getElementById('bakaiAppChatStyle')) return;
    const st = document.createElement('style');
    st.id = 'bakaiAppChatStyle';
    st.textContent = `
      .bac-fab {
        position: fixed;
        bottom: calc(16px + env(safe-area-inset-bottom, 0px));
        left: 76px;
        z-index: 96;
        width: 52px; height: 52px; border-radius: 50%; border: none;
        background: linear-gradient(135deg, #1B365D 0%, #2563EB 100%);
        color: #fff; cursor: pointer;
        display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1px;
        box-shadow: 0 6px 18px rgba(37,99,235,0.36);
        transition: transform 0.14s ease, box-shadow 0.14s ease;
        font-family: inherit;
      }
      .bac-fab.bac-solo { left: 16px; }
      .bac-fab:active { transform: scale(0.93); }
      .bac-fab-lbl { font-size: 9px; font-weight: 900; line-height: 1; letter-spacing: -0.02em; }
      body.bakai-drawer-open .bac-fab,
      body.bac-open .bac-fab,
      body.bac-open .bakai-fab { display: none !important; }
      @media print { .bac-fab, .bac-backdrop, .bac-drawer, .bac-toast { display: none !important; } }

      .bac-link, .bac-cow-chip, .bac-tbtn {
        transition: transform 0.1s ease, background-color 0.16s ease, box-shadow 0.16s ease;
      }
      .bac-link:hover { background: rgba(37,99,235,0.08); border-radius: 4px; }
      .bac-link:active, .bac-cow-chip:active, .bac-tbtn:active { transform: scale(0.95); }
      .bac-tbtn:hover { background: #E2E8F0; }
      @keyframes bacClickPulse {
        0% { box-shadow: 0 0 0 0 rgba(37,99,235,0.45); }
        100% { box-shadow: 0 0 0 8px rgba(37,99,235,0); }
      }
      .bac-clicked-pulse { animation: bacClickPulse 0.45s ease-out; }
      .bac-toast {
        position: fixed; bottom: 22px; left: 50%; transform: translateX(-50%);
        background: #0F172A; color: #fff; padding: 7px 14px; border-radius: 999px;
        font-size: 12.5px; font-weight: 700; z-index: 1200;
        box-shadow: 0 8px 24px rgba(15,23,42,0.28); display: none; pointer-events: none;
      }
      .bac-toast.open { display: block; }

      .bac-backdrop {
        position: fixed; inset: 0; z-index: 990;
        background: rgba(15,23,42,0.42); backdrop-filter: blur(2px);
        opacity: 0; pointer-events: none; transition: opacity 0.18s ease;
      }
      .bac-backdrop.open { opacity: 1; pointer-events: auto; }

      .bac-drawer {
        position: fixed; top: 0; left: 0; bottom: 0; z-index: 995;
        width: min(440px, 100vw); max-width: 100vw;
        background: #F6F8FB; color: #0F172A;
        display: flex; flex-direction: column;
        box-shadow: 8px 0 32px rgba(15,23,42,0.22);
        transform: translateX(-105%); transition: transform 0.22s ease;
        direction: rtl; font-family: inherit; touch-action: manipulation;
      }
      .bac-drawer.open { transform: translateX(0); }

      .bac-hdr {
        background: #1B365D; color: #fff;
        padding: 12px 14px; display: flex; align-items: center; justify-content: space-between; gap: 8px;
        flex-shrink: 0;
      }
      .bac-hdr-info { min-width: 0; }
      .bac-hdr-title { font-size: 16px; font-weight: 900; line-height: 1.2; }
      .bac-hdr-ctx {
        font-size: 11.5px; color: #BFDBFE; font-weight: 700; margin-top: 2px;
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
      }
      .bac-hdr-btns { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
      .bac-hdr-btn {
        background: rgba(255,255,255,0.14); color: #fff; border: 1px solid rgba(255,255,255,0.22);
        border-radius: 9px; padding: 5px 9px; font-size: 12px; font-weight: 800; cursor: pointer; font-family: inherit;
      }
      .bac-hdr-btn:hover { background: rgba(255,255,255,0.24); }

      .bac-quick {
        padding: 8px 12px; background: #EFF4FA; border-bottom: 1px solid #D6DFEA;
        display: flex; gap: 6px; overflow-x: auto; flex-shrink: 0;
      }
      .bac-qchip {
        flex: 0 0 auto; border: 1px solid #B6C7DE; background: #fff; color: #1B365D;
        border-radius: 999px; padding: 5px 11px; font-size: 12px; font-weight: 800;
        cursor: pointer; font-family: inherit; white-space: nowrap;
      }
      .bac-qchip:hover { background: #E2ECF8; }
      .bac-suggest-wrap {
        margin-top: 8px; padding-top: 7px; border-top: 1px dashed #CBD5E1;
        display: flex; flex-wrap: wrap; gap: 6px;
      }
      .bac-suggest-chip {
        background: #EFF6FF; color: #1E3A8A; border: 1.5px solid #93C5FD;
        border-radius: 999px; padding: 4px 10px; font-size: 12px; font-weight: 800;
        cursor: pointer; font-family: inherit; text-align: right;
      }
      .bac-suggest-chip:hover { background: #DBEAFE; }
      .bac-work-wrap { display: flex; flex-direction: column; gap: 6px; }
      .bac-work-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-weight: 800; color: #1B365D; font-size: 13px; }
      .bac-work-meta { font-size: 11px; font-weight: 700; color: #64748B; background: #EFF4FA; border-radius: 999px; padding: 1px 7px; }
      .bac-work-quip { font-size: 12.5px; color: #334155; font-weight: 600; background: #F8FAFC; border-right: 3px solid #60A5FA; padding: 5px 9px; border-radius: 7px; line-height: 1.45; }
      .bac-work-quip.is-dyk { background: #FFFBEB; border-right-color: #F59E0B; color: #78350F; font-weight: 700; }
      .bac-dyk-vid { margin-top: 6px; border-radius: 9px; overflow: hidden; border: 1.5px solid #FCD34D; background: #0F172A; max-width: 260px; }
      .bac-dyk-vid video { display: block; width: 100%; max-height: 152px; object-fit: cover; }
      .bac-dyk-cap { font-size: 10.5px; font-weight: 800; color: #FEF3C7; background: rgba(15,23,42,0.88); padding: 2px 7px; }

      .bac-msgs {
        flex: 1; overflow-y: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px;
      }
      .bac-msg {
        max-width: 92%; padding: 10px 12px; border-radius: 14px;
        font-size: 14px; line-height: 1.55; word-break: break-word;
      }
      .bac-msg.user {
        align-self: flex-start; background: #1B365D; color: #fff;
        border-bottom-right-radius: 4px; font-weight: 600;
      }
      .bac-msg.bot {
        align-self: flex-end; background: #fff; color: #0F172A;
        border: 1px solid #D6DFEA; border-bottom-left-radius: 4px;
        box-shadow: 0 1px 4px rgba(15,23,42,0.05);
      }
      .bac-p { margin: 0 0 6px; }
      .bac-p:last-child { margin-bottom: 0; }
      .bac-h { font-weight: 900; color: #1B365D; margin: 8px 0 4px; font-size: 14.5px; }
      .bac-list { margin: 4px 0 6px; padding-right: 18px; }
      .bac-list li { margin-bottom: 3px; }
      .bac-tbl-wrap { overflow-x: auto; margin: 6px 0; }
      .bac-tbl { width: 100%; border-collapse: collapse; font-size: 12.5px; }
      .bac-tbl th { background: #EFF4FA; color: #1B365D; padding: 5px 6px; text-align: right; border-bottom: 1.5px solid #CBD5E1; }
      .bac-tbl td { padding: 5px 6px; border-bottom: 1px solid #E2E8F0; }
      .bac-code { background: #EFF4FA; padding: 1px 4px; border-radius: 4px; font-size: 12.5px; }
      .bac-link { color: #2563EB; font-weight: 800; text-decoration: underline; }
      .bac-cow-chip {
        display: inline-block; background: #E0F2FE; color: #0369A1; border: 1px solid #BAE6FD;
        border-radius: 6px; padding: 0 5px; font-size: 13px; font-weight: 800; cursor: pointer; font-family: inherit;
      }
      .bac-cow-chip:hover { background: #BAE6FD; }
      .bac-actions-badge {
        margin-top: 7px; padding: 6px 9px; border-radius: 8px;
        background: #ECFDF5; border: 1px solid #A7F3D0; color: #065F46;
        font-size: 12px; font-weight: 800;
      }
      .bac-msg-tools {
        margin-top: 7px; padding-top: 6px; border-top: 1px solid #EEF2F6;
        display: flex; gap: 6px; flex-wrap: wrap;
      }
      .bac-tbtn {
        border: 1px solid #CBD5E1; background: #F8FAFC; color: #334155;
        border-radius: 7px; padding: 3px 8px; font-size: 11.5px; font-weight: 700; cursor: pointer; font-family: inherit;
      }
      .bac-tbtn:hover { background: #E2E8F0; }

      .bac-input-bar {
        padding: 10px 10px calc(10px + env(safe-area-inset-bottom, 0px));
        background: #fff; border-top: 1px solid #D6DFEA;
        display: flex; align-items: flex-end; gap: 6px; flex-shrink: 0;
      }
      .bac-input {
        flex: 1; min-height: 40px; max-height: 110px; resize: none;
        border: 1.5px solid #B6C7DE; border-radius: 12px; padding: 9px 11px;
        font-size: 14.5px; font-family: inherit; outline: none; background: #F8FAFC;
      }
      .bac-input:focus { border-color: #2563EB; background: #fff; }
      @media (max-width: 760px) { .bac-input { font-size: 16px !important; } }
      .bac-mic {
        width: 40px; height: 40px; border-radius: 50%; flex-shrink: 0;
        border: 1.5px solid #B6C7DE; background: #fff; color: #1B365D;
        display: inline-flex; align-items: center; justify-content: center; cursor: pointer;
      }
      .bac-mic.rec { background: #DC2626; color: #fff; border-color: #DC2626; }
      .bac-send {
        height: 40px; padding: 0 14px; border-radius: 12px; border: none;
        background: #1B365D; color: #fff; font-size: 14px; font-weight: 800;
        cursor: pointer; font-family: inherit; flex-shrink: 0;
      }
      .bac-send:disabled { opacity: 0.55; cursor: not-allowed; }
    `;
    document.head.appendChild(st);
  }

  function updateFabPlacement() {
    const fab = document.getElementById('bakaiAppChatFab');
    if (!fab) return;
    const addBtn = document.getElementById('bakaiFabAddBtn');
    const addVisible = addBtn && addBtn.style.display !== 'none';
    fab.classList.toggle('bac-solo', !addVisible);
  }

  function refreshContextBanner() {
    if (!_cfg) return;
    const ctxEl = document.getElementById('bacHdrCtx');
    if (ctxEl) {
      let txt = '';
      if (typeof _cfg.getContextLabel === 'function') {
        try { txt = String(_cfg.getContextLabel() || ''); } catch (_) {}
      }
      ctxEl.textContent = txt || `רפת ${getFarmId()} · ראייה מלאה + קונטקסט מסך`;
    }
    const qWrap = document.getElementById('bacQuickWrap');
    if (qWrap && typeof _cfg.getQuickPrompts === 'function') {
      let prompts = [];
      try { prompts = _cfg.getQuickPrompts() || []; } catch (_) {}
      qWrap.innerHTML = prompts.slice(0, 6).map(p => {
        const label = typeof p === 'string' ? p : (p.label || p.prompt || '');
        const prompt = typeof p === 'string' ? p : (p.prompt || p.label || '');
        const fillOnly = typeof p === 'object' && !!p.fillOnly;
        return `<button type="button" class="bac-qchip" data-prompt="${esc(prompt)}" data-fill="${fillOnly ? '1' : '0'}">${esc(label)}</button>`;
      }).join('');
      qWrap.style.display = prompts.length ? 'flex' : 'none';
    }
  }

  let _bacToastTimer = null;
  function showBacToast(msg, ms) {
    let t = document.getElementById('bacToast');
    if (!t) {
      t = document.createElement('div');
      t.id = 'bacToast';
      t.className = 'bac-toast';
      document.body.appendChild(t);
    }
    t.textContent = msg;
    t.classList.add('open');
    clearTimeout(_bacToastTimer);
    _bacToastTimer = setTimeout(() => t.classList.remove('open'), ms || 1700);
  }

  function pulseBacEl(el) {
    if (!el) return;
    el.classList.remove('bac-clicked-pulse');
    void el.offsetWidth;
    el.classList.add('bac-clicked-pulse');
  }

  function wireMsgInteractions(el, rawText) {
    el.querySelectorAll('.bac-cow-chip').forEach(btn => {
      if (btn.dataset.wired) return;
      btn.dataset.wired = '1';
      btn.addEventListener('click', () => {
        const tag = btn.getAttribute('data-cow-tag');
        if (!tag) return;
        pulseBacEl(btn);
        showBacToast(`⏳ פותח כרטיס פרה #${tag}...`);
        if (_cfg && typeof _cfg.onOpenCow === 'function') {
          _cfg.onOpenCow(tag);
        } else {
          window.open(`/app/cowcard/?farm=${encodeURIComponent(getFarmId())}&cow=${encodeURIComponent(tag)}`, '_blank', 'noopener');
        }
      });
    });
    el.querySelectorAll('.bac-link').forEach(lnk => {
      if (lnk.dataset.wired) return;
      lnk.dataset.wired = '1';
      lnk.addEventListener('click', () => {
        pulseBacEl(lnk);
        const label = lnk.textContent.trim().slice(0, 32) || 'קישור';
        showBacToast(`⏳ פותח ${label}...`);
      });
    });
    const cp = el.querySelector('[data-bac-copy]');
    if (cp && !cp.dataset.wired) {
      cp.dataset.wired = '1';
      cp.addEventListener('click', () => {
        pulseBacEl(cp);
        navigator.clipboard?.writeText(rawText).then(() => {
          cp.textContent = '✓ הועתק';
          showBacToast('✓ הטקסט הועתק');
          setTimeout(() => { cp.textContent = '📋 העתק'; }, 1400);
        }).catch(() => {});
      });
    }
    const wa = el.querySelector('[data-bac-wa]');
    if (wa && !wa.dataset.wired) {
      wa.dataset.wired = '1';
      wa.addEventListener('click', () => {
        pulseBacEl(wa);
        showBacToast('📲 פותח WhatsApp...');
        window.open('https://wa.me/?text=' + encodeURIComponent(rawText), '_blank', 'noopener');
      });
    }
    el.querySelectorAll('[data-bac-suggest]').forEach((sb) => {
      if (sb.dataset.wired) return;
      sb.dataset.wired = '1';
      sb.addEventListener('click', () => {
        pulseBacEl(sb);
        const sq = sb.getAttribute('data-bac-suggest') || '';
        if (sq) sendQuestion(sq);
      });
    });
    el.querySelectorAll('[data-bac-lazy-vid]').forEach((vw) => {
      if (vw.dataset.wired) return;
      vw.dataset.wired = '1';
      const btn = vw.querySelector('button');
      if (btn) {
        btn.addEventListener('click', () => {
          const vu = vw.getAttribute('data-bac-lazy-vid') || '';
          const lb = vw.getAttribute('data-bac-lazy-lbl') || 'סרטון CattleEye';
          if (!vu) return;
          vw.innerHTML = `<video controls autoplay playsinline preload="metadata" src="${esc(vu)}" style="max-height:200px;"></video><div class="bac-dyk-cap" style="display:flex;justify-content:space-between;"><span>${esc(lb)}</span><a href="${esc(vu)}" target="_blank" rel="noopener" style="color:#93C5FD;">↗ פתח</a></div>`;
        });
      }
    });
  }

  function appendMsg(role, content, actionNotes) {
    const box = document.getElementById('bacMsgs');
    if (!box) return null;
    const div = document.createElement('div');
    div.className = 'bac-msg ' + (role === 'user' ? 'user' : 'bot');
    if (role === 'user') {
      div.textContent = content;
    } else {
      setBotDiv(div, content, actionNotes);
    }
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
    return div;
  }

  function getSelectedLang() {
    if (typeof global.getBakaiLang === 'function') return global.getBakaiLang();
    const raw = String(
      localStorage.getItem('bakai_lang') ||
      localStorage.getItem('bakai_app_lang') ||
      localStorage.getItem('bakai_ui_lang') ||
      localStorage.getItem('bakai_chat_lang') ||
      'he'
    ).trim().toLowerCase();
    return (raw === 'he' || raw === 'en' || raw === 'th' || raw === 'ml') ? raw : 'he';
  }
  function detectLang(text, pref) {
    if (typeof global.__bakaiDetectChatLang === 'function') return global.__bakaiDetectChatLang(text, pref);
    const p = String(pref || '').trim().toLowerCase();
    if (p === 'he' || p === 'en' || p === 'th' || p === 'ml') return p;
    const s = String(text || '');
    const ml = (s.match(/[\u0D00-\u0D7F]/g) || []).length;
    const th = (s.match(/[\u0E00-\u0E7F]/g) || []).length;
    const he = (s.match(/[\u0590-\u05FF]/g) || []).length;
    const en = (s.match(/[A-Za-z]/g) || []).length;
    if (ml >= 2 && ml >= he && ml >= th) return 'ml';
    if (th >= 2 && th >= he && th >= ml) return 'th';
    if (he >= 1 && he >= th && he >= ml) return 'he';
    if (en >= 3 && he === 0 && th === 0 && ml === 0) return 'en';
    return 'he';
  }

  function setBotDiv(div, content, actionNotes, meta) {
    const raw = String(content || '').replace(/<<<\s*SUGGESTIONS[\s\S]*$/i, '').trim();
    const msgLang = (meta && meta.lang) || detectLang(raw, 'auto');
    div.dir = (msgLang === 'en' || msgLang === 'th' || msgLang === 'ml') ? 'ltr' : 'rtl';
    div.style.textAlign = msgLang === 'he' ? 'right' : 'left';
    const actHtml = (actionNotes && actionNotes.length)
      ? `<div class="bac-actions-badge">✓ ${esc(actionNotes.join(' · '))}</div>`
      : '';
    const modelMeta = (meta && meta.model)
      ? `<div class="bac-actions-badge" dir="ltr" style="background:#EFF4FA;color:#1B365D;">🤖 ${esc(meta.model)}${meta.verified ? ' · ✓ מאומת' : ''}</div>`
      : '';
    const sugList = (meta && Array.isArray(meta.suggestions)) ? meta.suggestions : [];
    const sugHtml = sugList.length
      ? `<div class="bac-suggest-wrap">${sugList.slice(0, 3).map(s => {
          const lbl = esc(String((s && s.label) || '').trim());
          const prm = esc(String((s && s.prompt) || (s && s.label) || '').trim());
          return (lbl && prm) ? `<button type="button" class="bac-suggest-chip" data-bac-suggest="${prm}">${lbl}</button>` : '';
        }).join('')}</div>`
      : '';
    div.innerHTML =
      renderMd(raw) +
      sugHtml +
      actHtml +
      modelMeta +
      `<div class="bac-msg-tools">
        <button type="button" class="bac-tbtn" data-bac-copy="1">📋 העתק</button>
        <button type="button" class="bac-tbtn" data-bac-wa="1">📲 ווטסאפ</button>
      </div>`;
    wireMsgInteractions(div, raw);
  }

  async function loadExistingSession() {
    const box = document.getElementById('bacMsgs');
    if (!box) return;
    const sid = getSessionId();
    if (!sid) {
      renderWelcome();
      return;
    }
    try {
      const r = await fetch(`/api/farms/${encodeURIComponent(getFarmId())}/chat/sessions/${encodeURIComponent(sid)}?days=0&limit=30`, {
        credentials: 'same-origin',
        headers: getAuthHeaders(),
      });
      if (!r.ok) {
        setSessionId('');
        renderWelcome();
        return;
      }
      const d = await r.json();
      const msgs = d.messages || [];
      box.innerHTML = '';
      if (!msgs.length) {
        renderWelcome();
        return;
      }
      msgs.forEach(m => appendMsg(m.role === 'user' ? 'user' : 'bot', m.content || ''));
    } catch (_) {
      renderWelcome();
    }
  }

  function renderWelcome() {
    const box = document.getElementById('bacMsgs');
    if (!box) return;
    const welcome = (_cfg && _cfg.welcomeText) ||
      'שלום! אני בקאי בקונטקסט של המסך הפתוח — אפשר לשאול אותי שאלות הבהרה, לחפש פרות או לבקש עדכונים ישירות כאן.';
    box.innerHTML = '';
    const div = document.createElement('div');
    div.className = 'bac-msg bot bac-welcome-msg';
    div.innerHTML = renderMd(welcome);
    box.appendChild(div);
  }

  async function handleUiActions(actions) {
    if (!Array.isArray(actions) || !actions.length) return [];
    const notes = [];
    for (const a of actions) {
      if (!a || typeof a !== 'object') continue;
      if (a.type === 'navigate_cow' && a.cow_tag) {
        notes.push(`עברתי לכרטיס פרה #${a.cow_tag}`);
      } else if (a.type === 'refresh_insem') {
        notes.push(a.cow_number ? `תור המזריע עודכן (פרה #${a.cow_number})` : 'תור המזריע רוענן');
      }
    }
    if (_cfg && typeof _cfg.onUiActions === 'function') {
      try { await _cfg.onUiActions(actions); } catch (_) {}
    }
    refreshContextBanner();
    return notes;
  }

  async function sendQuestion(overrideText) {
    if (_sending) {
      _userStopped = true;
      if (_abortCtrl) { try { _abortCtrl.abort(); } catch (_) {} }
      return;
    }
    const inp = document.getElementById('bacInput');
    const sendBtn = document.getElementById('bacSendBtn');
    const box = document.getElementById('bacMsgs');
    if (!inp || !box) return;
    const q = (typeof overrideText === 'string' ? overrideText : inp.value).trim();
    if (!q) return;

    _sending = true;
    _userStopped = false;
    _abortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    inp.value = '';
    setBacSendStopMode(true);

    appendMsg('user', q);
    const botDiv = document.createElement('div');
    botDiv.className = 'bac-msg bot';
    botDiv.textContent = '⏳ בודק נתונים בקונטקסט המסך...';
    box.appendChild(botDiv);
    box.scrollTop = box.scrollHeight;

    const appContext = (_cfg && typeof _cfg.getAppContext === 'function')
      ? (_cfg.getAppContext() || { app: _cfg.app })
      : { app: (_cfg && _cfg.app) || 'app' };

    const farmId = getFarmId();
    let sid = getSessionId();
    if (!sid) {
      try {
        const sr = await fetch(`/api/farms/${encodeURIComponent(farmId)}/chat/sessions`, {
          method: 'POST',
          credentials: 'same-origin',
          headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
          body: JSON.stringify({ title: `${(_cfg && _cfg.title) || 'צ׳אט אפליקציה'} · ${q.slice(0, 36)}` }),
        });
        if (sr.ok) {
          const sd = await sr.json();
          if (sd && sd.session && sd.session.session_id) {
            sid = sd.session.session_id;
            setSessionId(sid);
          }
        }
      } catch (_) {}
    }

    const reqBody = JSON.stringify({
      question: q,
      session_id: sid || null,
      app_context: appContext,
      lang: getSelectedLang(),
    });

    const t0 = Date.now();
    let liveStatus = 'בודק נתונים בקונטקסט המסך...';
    let stepCnt = 1;
    let streamingStarted = false;
    const fallbackQuips = [
      '🤠 שאלה טובה — נכנס לסככת הנתונים לבדוק...',
      '💡 הידעת? כדי לייצר ליטר חלב אחד בלבד, זורמים דרך העטין של הפרה כ־450 ליטר דם!',
      '🐄 הפרות מעלות גרה ואני מעלה שאילתות במסד...',
      '💡 הידעת? פרה בוגרת מעלה גרה כ־8 שעות ביממה ומייצרת כ־150 ליטר רוק ביום!',
      '📚 מצליב רשומות מנעה ומאפימילק שלא תתפספס אף פרה...',
      '💡 הידעת? מנוחה נוחה בסככה מגבירה את זרימת הדם לעטין בכ־25% לעומת עמידה!',
      '🏁 ישורת אחרונה במכון הנתונים — עוד רגע אצלך!'
    ];
    let _bacDykCache = global.__bakaiAppDykByFarm || (global.__bakaiAppDykByFarm = {});
    if (!_bacDykCache[farmId]) {
      fetch(`/api/farms/${encodeURIComponent(farmId)}/chat/did-you-know`, {
        credentials: 'same-origin',
        headers: getAuthHeaders(),
      }).then(r => r.ok ? r.json() : {}).then(d => {
        if (d && Array.isArray(d.items) && d.items.length) _bacDykCache[farmId] = d.items;
        else if (d && Array.isArray(d.facts) && d.facts.length) _bacDykCache[farmId] = d.facts.map(t => ({ text: t }));
      }).catch(() => {});
    }
    const toBacObj = (v) => (v && typeof v === 'object') ? v : { text: String(v || '') };
    const buildBacDeck = () => {
      const lp = getSelectedLang();
      if (typeof global.__bakaiBuildWaitingQuipDeck === 'function') {
        return global.__bakaiBuildWaitingQuipDeck(q, farmId, lp).map(toBacObj);
      }
      const ff = (Array.isArray(_bacDykCache[farmId]) ? _bacDykCache[farmId] : []).map(toBacObj);
      const fb = fallbackQuips.map(toBacObj);
      if (!ff.length) return fb;
      const withVid = [...ff.filter(x => x.has_video || x.video_url), ...ff.filter(x => !x.has_video && !x.video_url)];
      return [fb[0], withVid[0], fb[2], withVid[1] || fb[1], fb[4], fb[6]].filter(Boolean);
    };
    const quipDeck = buildBacDeck();
    const rotateMs = Number(global.__bakaiQuipRotateMs) || 9500;
    let lastBacQIdx = -1;
    function renderBacWaiting() {
      if (streamingStarted) return;
      const elapsed = Math.max(0, Date.now() - t0);
      const sec = Math.max(1, Math.round(elapsed / 1000));
      const showQ = elapsed >= 1500 && quipDeck.length > 0;
      const qIdx = showQ ? Math.min(quipDeck.length - 1, Math.floor((elapsed - 1500) / rotateMs)) : -1;
      const qItem = qIdx >= 0 ? toBacObj(quipDeck[qIdx]) : null;
      const qTxt = qItem ? String(qItem.text || '') : '';
      let topRow = botDiv.querySelector('.bac-work-top');
      if (!topRow) {
        botDiv.innerHTML = `<div class="bac-work-wrap"><div class="bac-work-top"></div><div class="bac-work-quip" style="display:none;"></div></div>`;
        topRow = botDiv.querySelector('.bac-work-top');
      }
      if (topRow) {
        topRow.innerHTML = `<span>⏳ ${esc(liveStatus)}</span><span class="bac-work-meta">${stepCnt > 1 ? 'שלב ' + stepCnt + ' · ' : ''}${sec} שנ׳</span>`;
      }
      const qEl = botDiv.querySelector('.bac-work-quip');
      if (qEl) {
        if (!qTxt) {
          qEl.style.display = 'none';
        } else if (qIdx !== lastBacQIdx) {
          lastBacQIdx = qIdx;
          if (typeof global.__bakaiRememberShownQuip === 'function') global.__bakaiRememberShownQuip(qItem);
          const isDyk = qTxt.includes('הידעת?');
          qEl.style.display = 'block';
          qEl.className = 'bac-work-quip' + (isDyk ? ' is-dyk' : '');
          qEl.textContent = qTxt;
          box.scrollTop = box.scrollHeight;
        }
      }
    }
    renderBacWaiting();
    const bacTick = setInterval(renderBacWaiting, 1000);

    let donePayload = null;
    try {
      // Primary: SSE streaming endpoint
      try {
        const sRes = await fetch(`/api/farms/${encodeURIComponent(farmId)}/chat/stream`, {
          method: 'POST',
          credentials: 'same-origin',
          signal: _abortCtrl ? _abortCtrl.signal : undefined,
          headers: getAuthHeaders({ 'Content-Type': 'application/json', 'Accept': 'text/event-stream' }),
          body: reqBody,
        });
        if (sRes.ok && sRes.body && typeof sRes.body.getReader === 'function') {
          const reader = sRes.body.getReader();
          const decoder = new TextDecoder('utf-8');
          let buf = '';
          let streamTxt = '';
          while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            buf += decoder.decode(value, { stream: true });
            const frames = buf.split('\n\n');
            buf = frames.pop() || '';
            for (const frame of frames) {
              const line = frame.split('\n').find(l => l.startsWith('data:'));
              if (!line) continue;
              let ev = null;
              try { ev = JSON.parse(line.slice(5).trim()); } catch (_) { continue; }
              if (!ev) continue;
              if (ev.type === 'session' && ev.session_id) {
                setSessionId(ev.session_id);
              } else if (ev.type === 'status' && ev.text && !streamTxt) {
                if (String(ev.text) !== liveStatus) {
                  stepCnt += 1;
                  liveStatus = String(ev.text);
                }
                renderBacWaiting();
              } else if (ev.type === 'chunk' && ev.text) {
                streamingStarted = true;
                streamTxt += String(ev.text);
                botDiv.innerHTML = renderMd(streamTxt.replace(/<<<\s*SUGGESTIONS[\s\S]*$/i, ''));
                box.scrollTop = box.scrollHeight;
              } else if (ev.type === 'done') {
                donePayload = ev.payload || {};
              }
            }
          }
        }
      } catch (_) {}

      // Fallback: synchronous /chat endpoint
      if (!donePayload && !_userStopped) {
        _abortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
        const res = await fetch(`/api/farms/${encodeURIComponent(farmId)}/chat`, {
          method: 'POST',
          credentials: 'same-origin',
          signal: _abortCtrl ? _abortCtrl.signal : undefined,
          headers: getAuthHeaders({ 'Content-Type': 'application/json' }),
          body: reqBody,
        });
        if (res.ok) donePayload = await res.json();
      }

      streamingStarted = true;
      if (_userStopped) {
        botDiv.textContent = '⏹ העיבוד נעצר.';
      } else if (donePayload) {
        if (donePayload.session_id) setSessionId(donePayload.session_id);
        const notes = await handleUiActions(donePayload.ui_actions || []);
        setBotDiv(botDiv, donePayload.answer || 'לא התקבלה תשובה.', notes, {
          model: donePayload.model || '',
          verified: !!donePayload.verified,
          suggestions: Array.isArray(donePayload.suggestions) ? donePayload.suggestions : [],
          lang: donePayload.lang || '',
        });
      } else {
        botDiv.textContent = 'מצטער, העיבוד נקטע זמנית. נא לנסות שוב.';
      }
    } catch (_) {
      streamingStarted = true;
      botDiv.textContent = _userStopped ? '⏹ העיבוד נעצר.' : 'מצטער, אירעה שגיאת תקשורת. נא לנסות שוב.';
    } finally {
      clearInterval(bacTick);
      _abortCtrl = null;
      _sending = false;
      setBacSendStopMode(false);
      box.scrollTop = box.scrollHeight;
    }
  }

  let _rec = null;
  function toggleDictation() {
    const micBtn = document.getElementById('bacMicBtn');
    const inp = document.getElementById('bacInput');
    const SR = global.SpeechRecognition || global.webkitSpeechRecognition;
    if (!SR) {
      if (inp) inp.placeholder = 'הדפדפן לא תומך בהכתבה קולית — הקלד כאן...';
      return;
    }
    if (_rec) {
      try { _rec.stop(); } catch (_) {}
      _rec = null;
      if (micBtn) micBtn.classList.remove('rec');
      return;
    }
    const rec = new SR();
    const lp = getSelectedLang();
    rec.lang = lp === 'en' ? 'en-US' : (lp === 'th' ? 'th-TH' : (lp === 'ml' ? 'ml-IN' : 'he-IL'));
    rec.continuous = false;
    rec.interimResults = true;
    _rec = rec;
    if (micBtn) micBtn.classList.add('rec');
    let finalTxt = '';
    rec.onresult = (ev) => {
      let txt = '';
      for (let i = 0; i < ev.results.length; i++) {
        txt += ev.results[i][0].transcript + ' ';
      }
      finalTxt = txt.trim();
      if (inp) inp.value = finalTxt;
    };
    rec.onerror = () => {
      _rec = null;
      if (micBtn) micBtn.classList.remove('rec');
    };
    rec.onend = () => {
      _rec = null;
      if (micBtn) micBtn.classList.remove('rec');
      if (finalTxt) sendQuestion(finalTxt);
    };
    try { rec.start(); } catch (_) {
      _rec = null;
      if (micBtn) micBtn.classList.remove('rec');
    }
  }

  function openDrawer() {
    if (_open) return;
    _open = true;
    document.body.classList.add('bac-open');
    document.getElementById('bacBackdrop')?.classList.add('open');
    document.getElementById('bacDrawer')?.classList.add('open');
    refreshContextBanner();
    loadExistingSession();
    setTimeout(() => document.getElementById('bacInput')?.focus(), 180);
  }

  function closeDrawer() {
    if (!_open) return;
    _open = false;
    document.body.classList.remove('bac-open');
    document.getElementById('bacBackdrop')?.classList.remove('open');
    document.getElementById('bacDrawer')?.classList.remove('open');
  }

  function mountDom() {
    if (isEmbeddedOrShare() || !document.body) return;
    injectStyles();
    if (!document.getElementById('bakaiAppChatFab')) {
      const fab = document.createElement('button');
      fab.id = 'bakaiAppChatFab';
      fab.type = 'button';
      fab.className = 'bac-fab no-print';
      fab.title = (_cfg && _cfg.title) || 'שאל את בקאי בקונטקסט המסך';
      fab.setAttribute('aria-label', fab.title);
      fab.innerHTML =
        '<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">' +
          '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>' +
        '</svg>' +
        '<span class="bac-fab-lbl">בקאי</span>';
      fab.addEventListener('click', openDrawer);
      document.body.appendChild(fab);
    }

    if (!document.getElementById('bacDrawer')) {
      const bd = document.createElement('div');
      bd.id = 'bacBackdrop';
      bd.className = 'bac-backdrop';
      bd.addEventListener('click', closeDrawer);
      document.body.appendChild(bd);

      const dr = document.createElement('aside');
      dr.id = 'bacDrawer';
      dr.className = 'bac-drawer';
      dr.innerHTML = `
        <div class="bac-hdr">
          <div class="bac-hdr-info">
            <div class="bac-hdr-title" id="bacHdrTitle">${esc((_cfg && _cfg.title) || 'בקאי · עוזר חכם')} <span id="bacVersionPill" dir="ltr" style="font-size:10.5px;font-weight:800;padding:2px 7px;border-radius:999px;background:rgba(255,255,255,0.2);color:#fff;margin-right:6px;"></span></div>
            <div class="bac-hdr-ctx" id="bacHdrCtx">טוען קונטקסט...</div>
          </div>
          <div class="bac-hdr-btns" id="bacHdrBtns">
            <span id="bacLangBarHost" class="notranslate"></span>
            <button type="button" class="bac-hdr-btn" id="bacNewBtn" title="התחל שיחה חדשה באפליקציה">+ חדש</button>
            <button type="button" class="bac-hdr-btn" id="bacCloseBtn" aria-label="סגור">✕</button>
          </div>
        </div>
        <div class="bac-quick" id="bacQuickWrap"></div>
        <div class="bac-msgs" id="bacMsgs"></div>
        <div class="bac-input-bar">
          <button type="button" class="bac-mic" id="bacMicBtn" title="דבר עם בקאי">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" x2="12" y1="19" y2="22"/></svg>
          </button>
          <textarea class="bac-input" id="bacInput" rows="1" placeholder="שאל את בקאי..."></textarea>
          <button type="button" class="bac-send" id="bacSendBtn">שלח</button>
        </div>
      `;
      document.body.appendChild(dr);

      dr.querySelector('#bacCloseBtn').addEventListener('click', closeDrawer);
      const bacLangHost = dr.querySelector('#bacLangBarHost');
      if (bacLangHost) {
        if (typeof global.mountBakaiLangBar === 'function') {
          global.mountBakaiLangBar(bacLangHost, null);
        } else {
          // Compact BakAI 4-language bar fallback when bakai_lang_bar.js is not loaded (e.g. React build)
          const opts = [
            { c: 'he', l: 'עב' }, { c: 'en', l: 'EN' }, { c: 'th', l: 'ไทย' }, { c: 'ml', l: 'മ' },
          ];
          const bar = document.createElement('div');
          bar.className = 'bakai-lang-bar notranslate';
          bar.dir = 'ltr';
          bar.style.cssText = 'display:inline-flex;align-items:center;gap:2px;background:rgba(255,255,255,0.16);border:1px solid rgba(255,255,255,0.28);border-radius:8px;padding:2px;';
          bar.innerHTML = opts.map(o => `<button type="button" class="bakai-lang-btn" data-lang="${o.c}" style="border:none;background:transparent;color:#fff;font-size:10.5px;font-weight:800;padding:3px 5px;border-radius:5px;cursor:pointer;">${o.l}</button>`).join('');
          const syncBtns = (cur) => bar.querySelectorAll('.bakai-lang-btn').forEach(b => {
            const act = b.dataset.lang === cur;
            b.style.background = act ? '#fff' : 'transparent';
            b.style.color = act ? '#1B365D' : '#fff';
          });
          syncBtns(getSelectedLang());
          bar.querySelectorAll('.bakai-lang-btn').forEach(b => b.addEventListener('click', () => {
            const code = b.dataset.lang || 'he';
            try {
              localStorage.setItem('bakai_lang', code);
              localStorage.setItem('bakai_app_lang', code);
              localStorage.setItem('bakai_ui_lang', code);
              localStorage.setItem('bakai_chat_lang', code);
            } catch (_) {}
            syncBtns(code);
            applyBacPlaceholder();
            global.dispatchEvent(new CustomEvent('bakai-lang-change', { detail: { lang: code } }));
          }));
          bacLangHost.appendChild(bar);
        }
      }
      applyBacPlaceholder();
      global.addEventListener('bakai-lang-change', () => applyBacPlaceholder());
      (async function fillBacVer() {
        const el = document.getElementById('bacVersionPill');
        if (!el) return;
        if (global.__BAKAI_VERSION__ && global.__BAKAI_VERSION__.display) { el.textContent = global.__BAKAI_VERSION__.display; return; }
        try {
          const r = await fetch('/api/version', { credentials: 'same-origin' });
          if (r.ok) { const d = await r.json(); if (d && d.display) { global.__BAKAI_VERSION__ = d; el.textContent = d.display; } }
        } catch (_) {}
      })();
      dr.querySelector('#bacNewBtn').addEventListener('click', () => {
        setSessionId('');
        renderWelcome();
        document.getElementById('bacInput')?.focus();
      });
      dr.querySelector('#bacSendBtn').addEventListener('click', () => sendQuestion());
      dr.querySelector('#bacMicBtn').addEventListener('click', toggleDictation);
      dr.querySelector('#bacInput').addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !isTouchMobile()) {
          e.preventDefault();
          sendQuestion();
        }
      });
      dr.querySelector('#bacQuickWrap').addEventListener('click', (e) => {
        const btn = e.target.closest('.bac-qchip');
        if (!btn) return;
        const p = btn.getAttribute('data-prompt') || '';
        const fill = btn.getAttribute('data-fill') === '1';
        if (fill) {
          const inp = document.getElementById('bacInput');
          if (inp) { inp.value = p; inp.focus(); }
        } else {
          sendQuestion(p);
        }
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && _open) closeDrawer();
      });
    }

    updateFabPlacement();
    setTimeout(updateFabPlacement, 350);
  }

  global.initBakaiAppChat = function (cfg) {
    _cfg = cfg || {};
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', mountDom);
    } else {
      mountDom();
    }
  };

  global.refreshBakaiAppChatContext = function () {
    updateFabPlacement();
    if (_open) refreshContextBanner();
  };
})(window);
