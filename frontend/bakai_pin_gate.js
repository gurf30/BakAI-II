/**
 * BakAI-II Shared 6-Box Numeric PIN Login Gate Component.
 * - Renders 6 single-digit visible numeric squares (dir="ltr") that auto-advance and
 *   auto-submit immediately on the 6th digit (no Enter button needed).
 * - On rejection: shows red error, shakes, clears all 6 boxes, and focuses box #1.
 * - Includes an optional small toggle for legacy alphanumeric (BAK-...) codes.
 */
(function (global) {
  'use strict';

  function injectCssOnce() {
    if (document.getElementById('bakaiPinGateCss')) return;
    const st = document.createElement('style');
    st.id = 'bakaiPinGateCss';
    st.textContent = `
      .bpg-wrap { display: flex; flex-direction: column; align-items: center; gap: 10px; width: 100%; }
      .bpg-boxes { display: flex; gap: 7px; justify-content: center; direction: ltr; width: 100%; }
      .bpg-box {
        width: clamp(38px, 12vw, 48px);
        height: 54px;
        border: 2px solid #cbd5e1;
        border-radius: 12px;
        background: #ffffff;
        color: #1B365D;
        font-size: 22px;
        font-weight: 900;
        text-align: center;
        font-family: inherit;
        font-variant-numeric: tabular-nums;
        padding: 0;
        transition: border-color 0.14s, box-shadow 0.14s, background-color 0.14s;
      }
      .bpg-box:focus {
        outline: none;
        border-color: #2563EB;
        box-shadow: 0 0 0 3px rgba(37,99,235,0.2);
      }
      .bpg-box.filled { border-color: #1B365D; background: #F8FAFD; }
      .bpg-box.err { border-color: #dc2626; background: #fef2f2; }
      .bpg-box:disabled { opacity: 0.55; background: #f1f5f9; }
      @keyframes bpgShake {
        0%, 100% { transform: translateX(0); }
        20%, 60% { transform: translateX(-6px); }
        40%, 80% { transform: translateX(6px); }
      }
      .bpg-shake { animation: bpgShake 0.32s ease-in-out; }
      .bpg-status { min-height: 18px; font-size: 12.5px; font-weight: 800; text-align: center; }
      .bpg-status.busy { color: #2B4C7E; }
      .bpg-status.error { color: #b91c1c; }
      .bpg-status.info { color: #1B365D; background: #EFF6FF; border: 1px solid #BFDBFE; border-radius: 9px; padding: 6px 10px; line-height: 1.45; }
      .bpg-toggle-link {
        background: none; border: none; color: #52627A; font-size: 12px;
        font-weight: 700; text-decoration: underline; cursor: pointer; font-family: inherit; padding: 2px 6px;
      }
      .bpg-toggle-link:hover { color: #1B365D; }
      .bpg-alpha-box { display: flex; flex-direction: column; gap: 8px; width: 100%; }
      .bpg-alpha-inp {
        width: 100%; padding: 10px 12px; border: 2px solid #cbd5e1; border-radius: 10px;
        font-size: 15px; font-weight: 700; text-align: center; direction: ltr; font-family: inherit;
      }
      .bpg-alpha-btn {
        width: 100%; padding: 10px 14px; border-radius: 10px; border: none;
        background: #1B365D; color: #ffffff; font-weight: 800; font-size: 14px; cursor: pointer; font-family: inherit;
      }
      .bpg-alpha-btn:disabled { opacity: 0.55; }
    `;
    document.head.appendChild(st);
  }

  function escapeHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function normalizeDigits(str) {
    // Convert Arabic-Indic digits if any, keep only ASCII 0-9
    const map = { '٠':'0','١':'1','٢':'2','٣':'3','٤':'4','٥':'5','٦':'6','٧':'7','٨':'8','٩':'9' };
    return String(str || '').replace(/[٠-٩]/g, (d) => map[d] || d).replace(/\D/g, '');
  }

  function mount(targetElOrId, opts = {}) {
    injectCssOnce();
    const host = typeof targetElOrId === 'string' ? document.getElementById(targetElOrId) : targetElOrId;
    if (!host) return null;

    const length = 6;
    let mode = 'pin'; // 'pin' | 'alpha'
    let busy = false;
    let statusMsg = opts.initialError || '';
    let statusKind = statusMsg ? 'error' : ''; // '' | 'busy' | 'error' | 'info'
    if (!statusMsg) {
      try {
        const notice = (global.sessionStorage && global.sessionStorage.getItem('bakai_logout_notice')) || '';
        if (notice) {
          global.sessionStorage.removeItem('bakai_logout_notice');
          statusMsg = notice;
          statusKind = 'info';
        }
      } catch (_) {}
    }
    let inputs = [];

    function renderPinMode() {
      host.innerHTML = `
        <div class="bpg-wrap">
          <div class="bpg-boxes" dir="ltr">
            ${Array.from({ length }, (_, i) => `
              <input type="text" inputmode="numeric" pattern="[0-9]*"
                autocomplete="${i === 0 ? 'one-time-code' : 'off'}"
                maxlength="6" aria-label="ספרה ${i + 1} מתוך 6"
                class="bpg-box" data-bpg-idx="${i}" />
            `).join('')}
          </div>
          <div class="bpg-status ${statusKind}" data-bpg-status="1">${statusMsg ? escapeHtml(statusMsg) : ''}</div>
          <button type="button" class="bpg-toggle-link" data-bpg-mode="alpha">קוד מיוחד (אותיות / BAK)?</button>
        </div>
      `;
      inputs = Array.from(host.querySelectorAll('.bpg-box'));
      const boxRow = host.querySelector('.bpg-boxes');

      const syncFilledClasses = () => {
        inputs.forEach((inp) => inp.classList.toggle('filled', inp.value.length === 1));
      };

      const setUiBusy = (isBusy, msg = '', kind = '') => {
        busy = isBusy;
        statusMsg = msg;
        statusKind = kind;
        inputs.forEach((inp) => { inp.disabled = isBusy; });
        const stEl = host.querySelector('[data-bpg-status]');
        if (stEl) {
          stEl.className = `bpg-status ${kind}`;
          stEl.textContent = msg;
        }
      };

      const triggerSubmit = async (codeStr) => {
        if (busy || typeof opts.onSubmit !== 'function') return;
        setUiBusy(true, '⏳ בודק קוד...', 'busy');
        try {
          await opts.onSubmit(codeStr);
          setUiBusy(false, '', '');
        } catch (err) {
          const errMsg = (err && err.message) ? err.message : 'קוד גישה שגוי או פג תוקף';
          setUiBusy(false, errMsg, 'error');
          inputs.forEach((inp) => { inp.value = ''; inp.classList.remove('filled'); inp.classList.add('err'); });
          if (boxRow) {
            boxRow.classList.remove('bpg-shake');
            void boxRow.offsetWidth;
            boxRow.classList.add('bpg-shake');
          }
          setTimeout(() => {
            inputs.forEach((inp) => inp.classList.remove('err'));
            if (inputs[0]) inputs[0].focus();
          }, 340);
        }
      };

      inputs.forEach((inp, idx) => {
        inp.addEventListener('focus', () => {
          try { inp.select(); } catch {}
        });

        inp.addEventListener('input', () => {
          if (busy) return;
          const raw = normalizeDigits(inp.value);
          if (!raw) {
            inp.value = '';
            syncFilledClasses();
            return;
          }
          if (statusKind === 'error') {
            statusMsg = ''; statusKind = '';
            const stEl = host.querySelector('[data-bpg-status]');
            if (stEl) { stEl.className = 'bpg-status'; stEl.textContent = ''; }
            inputs.forEach((el) => el.classList.remove('err'));
          }
          // Handle iOS SMS autofill / multi-digit paste cleanly
          if (raw.length > 1) {
            const chars = raw.slice(0, length).split('');
            chars.forEach((ch, offset) => {
              const targetIdx = idx + offset < length ? idx + offset : offset;
              if (inputs[targetIdx]) inputs[targetIdx].value = ch;
            });
            syncFilledClasses();
            const full = inputs.map((x) => x.value).join('');
            if (full.length === length) {
              triggerSubmit(full);
            } else {
              const nextFocus = Math.min(length - 1, idx + chars.length);
              inputs[nextFocus]?.focus();
            }
            return;
          }

          inp.value = raw;
          syncFilledClasses();
          const full = inputs.map((x) => x.value).join('');
          if (full.length === length) {
            triggerSubmit(full);
          } else if (idx < length - 1) {
            inputs[idx + 1]?.focus();
          }
        });

        inp.addEventListener('keydown', (e) => {
          if (busy) return;
          if (e.key === 'Backspace') {
            if (inp.value) {
              inp.value = '';
              syncFilledClasses();
            } else if (idx > 0) {
              e.preventDefault();
              inputs[idx - 1].value = '';
              syncFilledClasses();
              inputs[idx - 1].focus();
            }
          } else if (e.key === 'ArrowLeft' && idx > 0) {
            e.preventDefault();
            inputs[idx - 1].focus();
          } else if (e.key === 'ArrowRight' && idx < length - 1) {
            e.preventDefault();
            inputs[idx + 1].focus();
          } else if (e.key === 'Enter') {
            const full = inputs.map((x) => x.value).join('');
            if (full.length === length) triggerSubmit(full);
          }
        });

        inp.addEventListener('paste', (e) => {
          if (busy) return;
          e.preventDefault();
          const pasted = normalizeDigits((e.clipboardData || window.clipboardData).getData('text')).slice(0, length);
          if (!pasted) return;
          for (let j = 0; j < length; j++) inputs[j].value = pasted[j] || '';
          syncFilledClasses();
          if (pasted.length === length) {
            triggerSubmit(pasted);
          } else {
            inputs[Math.min(length - 1, pasted.length)]?.focus();
          }
        });
      });

      host.querySelector('[data-bpg-mode="alpha"]')?.addEventListener('click', () => {
        mode = 'alpha';
        statusMsg = ''; statusKind = '';
        renderAlphaMode();
        setTimeout(() => host.querySelector('.bpg-alpha-inp')?.focus(), 30);
      });
    }

    function renderAlphaMode() {
      host.innerHTML = `
        <div class="bpg-wrap">
          <div class="bpg-alpha-box">
            <input type="text" class="bpg-alpha-inp" autocomplete="off" placeholder="BAK-XXXX-XXXX-XXXX" />
            <button type="button" class="bpg-alpha-btn">${escapeHtml(opts.submitLabel || 'כניסה')}</button>
          </div>
          <div class="bpg-status ${statusKind}" data-bpg-status="1">${statusMsg ? escapeHtml(statusMsg) : ''}</div>
          <button type="button" class="bpg-toggle-link" data-bpg-mode="pin">↩ חזרה לקוד 6 ספרות</button>
        </div>
      `;
      const inp = host.querySelector('.bpg-alpha-inp');
      const btn = host.querySelector('.bpg-alpha-btn');
      const stEl = host.querySelector('[data-bpg-status]');
      const goAlpha = async () => {
        const val = (inp.value || '').trim();
        if (!val || busy || typeof opts.onSubmit !== 'function') return;
        busy = true; btn.disabled = true; inp.disabled = true;
        if (stEl) { stEl.className = 'bpg-status busy'; stEl.textContent = '⏳ בודק קוד...'; }
        try {
          await opts.onSubmit(val);
        } catch (err) {
          if (stEl) {
            stEl.className = 'bpg-status error';
            stEl.textContent = (err && err.message) ? err.message : 'קוד גישה שגוי';
          }
          inp.focus(); inp.select();
        } finally {
          busy = false; btn.disabled = false; inp.disabled = false;
        }
      };
      btn?.addEventListener('click', goAlpha);
      inp?.addEventListener('keydown', (e) => { if (e.key === 'Enter') goAlpha(); });
      host.querySelector('[data-bpg-mode="pin"]')?.addEventListener('click', () => {
        mode = 'pin';
        statusMsg = ''; statusKind = '';
        renderPinMode();
        setTimeout(() => inputs[0]?.focus(), 30);
      });
    }

    renderPinMode();

    return {
      focus() {
        if (mode === 'pin') inputs[0]?.focus();
        else host.querySelector('.bpg-alpha-inp')?.focus();
      },
      reset(errMsg = '') {
        statusMsg = errMsg || '';
        statusKind = errMsg ? 'error' : '';
        if (mode === 'pin') renderPinMode();
        else renderAlphaMode();
        setTimeout(() => this.focus(), 40);
      },
      setError(errMsg) {
        statusMsg = errMsg || '';
        statusKind = errMsg ? 'error' : '';
        const stEl = host.querySelector('[data-bpg-status]');
        if (stEl) {
          stEl.className = `bpg-status ${statusKind}`;
          stEl.textContent = statusMsg;
        }
        if (mode === 'pin') {
          inputs.forEach((el) => { el.value = ''; el.classList.remove('filled'); });
          setTimeout(() => inputs[0]?.focus(), 40);
        }
      },
    };
  }

  function getUrlFarm() {
    try {
      const f = (new URLSearchParams(global.location.search).get('farm') || '').trim();
      return f === '320013' ? '0320013' : f;
    } catch (_) {
      return '';
    }
  }

  function isFarmAllowed(me, targetFarm) {
    if (!targetFarm) return true;
    const u = me && me.user;
    if (!u) return false;
    if (u.role === 'super_admin') return true;
    if (u.farm_id && String(u.farm_id) === String(targetFarm)) return true;
    return Array.isArray(me.farms) && me.farms.some((f) => String(f.farm_id) === String(targetFarm));
  }

  function mismatchMessage(me, targetFarm) {
    const u = (me && me.user) || {};
    const curFarm = (u.farm_id ? `רפת ${u.farm_id}` : 'רפת אחרת');
    const curLabel = u.label ? ` (${u.label})` : '';
    return `המכשיר מחובר כרגע אל ${curFarm}${curLabel}. קישור זה מוגבל לרפת ${targetFarm} בלבד — יש להזין קוד גישה של רפת ${targetFarm} (או קוד מנהל-על).`;
  }

  function showLockBadge(mountId, targetFarm, noteText) {
    if (!targetFarm) return;
    const host = typeof mountId === 'string' ? document.getElementById(mountId) : mountId;
    if (!host || !host.parentElement) return;
    let el = host.parentElement.querySelector('[data-bfl-badge="1"]');
    if (!el) {
      el = document.createElement('div');
      el.setAttribute('data-bfl-badge', '1');
      el.style.cssText = 'margin:4px 0 6px;padding:7px 11px;border-radius:10px;background:#EFF4FA;border:1px solid #B6C7DE;color:#1B365D;font-size:12.5px;font-weight:800;line-height:1.45;text-align:center;';
      host.parentElement.insertBefore(el, host);
    }
    el.innerHTML = '';
    const line1 = document.createElement('div');
    line1.textContent = `🔒 קישור מוגבל לרפת ${targetFarm}`;
    el.appendChild(line1);
    if (noteText) {
      const line2 = document.createElement('div');
      line2.style.cssText = 'font-weight:600;color:#92400e;font-size:11.5px;margin-top:3px;';
      line2.textContent = noteText;
      el.appendChild(line2);
    }
  }

  function installResilienceLayer() {
    if (global.__bakaiResilienceInstalled || typeof global.fetch !== 'function') return;
    global.__bakaiResilienceInstalled = true;

    const _rawFetch = global.fetch.bind(global);
    const isMainScope = (() => {
      try { return String((global.location && global.location.pathname) || '').startsWith('/app/main'); }
      catch (_) { return false; }
    })();
    const IDLE_SCOPE = isMainScope ? 'main' : 'portal';
    const IDLE_STATE_KEY = 'bakai_idle_state_' + IDLE_SCOPE;
    const IDLE_TOKEN_KEY = isMainScope ? 'bakai_main_session_token' : 'bakai_session_token';
    const IDLE_EXP_KEY = isMainScope ? 'bakai_main_session_exp' : 'bakai_session_exp';
    const IDLE_LOGOUT_URL = isMainScope ? '/api/admin/main/logout' : '/api/auth/logout';
    const IDLE_UNLOCK_URL = isMainScope ? '/api/admin/main/unlock' : '/api/auth/unlock';
    const IDLE_KEEPALIVE_URL = isMainScope ? '/api/admin/main/keepalive' : '/api/auth/keepalive';
    const IDLE_KEEPALIVE_INTERVAL_MS = 4 * 60 * 1000;
    let _idleLogoutRunning = false;
    let _idleLastActivityWriteAt = 0;
    let _idleLastKeepaliveAt = 0;
    let _idlePinCtrl = null;
    let _idleTicker = null;

    function readIdleState() {
      try {
        const raw = global.localStorage.getItem(IDLE_STATE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        return (parsed && typeof parsed === 'object') ? parsed : null;
      } catch (_) {
        return null;
      }
    }

    function writeIdleState(st) {
      try {
        if (!st) {
          global.localStorage.removeItem(IDLE_STATE_KEY);
        } else {
          global.localStorage.setItem(IDLE_STATE_KEY, JSON.stringify(st));
        }
      } catch (_) {}
    }

    function clearIdleState() {
      writeIdleState(null);
      hideIdleLockOverlay();
    }

    function isIdleLockedNow() {
      const st = readIdleState();
      if (!st || !st.enabled) return false;
      const idleMs = Math.max(0, Date.now() - Number(st.lastActiveAt || Date.now()));
      return Boolean(st.locked || (st.lockAfterMs > 0 && idleMs >= st.lockAfterMs));
    }

    function hideIdleLockOverlay() {
      const el = document.getElementById('bakaiIdleLockOverlay');
      if (el) el.remove();
      _idlePinCtrl = null;
    }

    async function performIdleLogout(reasonText) {
      if (_idleLogoutRunning) return;
      _idleLogoutRunning = true;
      hideIdleLockOverlay();
      writeIdleState(null);
      try {
        global.localStorage.removeItem(IDLE_TOKEN_KEY);
        global.localStorage.removeItem(IDLE_EXP_KEY);
      } catch (_) {}
      try {
        if (reasonText && global.sessionStorage) {
          global.sessionStorage.setItem('bakai_logout_notice', String(reasonText));
        }
      } catch (_) {}
      try {
        await _rawFetch(IDLE_LOGOUT_URL, { method: 'POST', credentials: 'same-origin' });
      } catch (_) {}
      global.location.reload();
    }

    function showIdleLockOverlay(st) {
      if (_idleLogoutRunning) return;
      const existing = document.getElementById('bakaiIdleLockOverlay');
      if (existing) {
        const sub = existing.querySelector('[data-bpg-lock-user="1"]');
        if (sub && st && st.userLabel) {
          const roleHe = st.role === 'super_admin' ? 'מנהל-על' : (st.role === 'farm_admin' ? 'מנהל רפת' : 'מנהל');
          sub.textContent = `${roleHe} · ${st.userLabel}`;
        }
        return;
      }
      const roleHe = (st && st.role === 'super_admin') ? 'מנהל-על' : ((st && st.role === 'farm_admin') ? 'מנהל רפת' : 'מנהל');
      const userText = (st && st.userLabel) ? `${roleHe} · ${st.userLabel}` : roleHe;
      const modal = document.createElement('div');
      modal.id = 'bakaiIdleLockOverlay';
      modal.style.cssText = 'position:fixed;inset:0;z-index:2147483000;background:rgba(15,23,42,0.78);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);display:flex;align-items:center;justify-content:center;padding:18px;direction:rtl;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;';
      modal.innerHTML = `
        <div style="max-width:420px;width:100%;background:#ffffff;border-radius:22px;padding:24px 20px;box-shadow:0 24px 60px rgba(0,0,0,0.42);border:1.5px solid #cbd5e1;text-align:center;">
          <div style="font-size:36px;line-height:1;margin-bottom:8px;">🔒</div>
          <h2 style="margin:0 0 6px;font-size:20px;font-weight:900;color:#1B365D;">מצב מנהל ננעל</h2>
          <div data-bpg-lock-user="1" style="display:inline-block;padding:4px 12px;border-radius:999px;background:#EFF6FF;border:1px solid #BFDBFE;color:#1B365D;font-size:12.5px;font-weight:800;margin-bottom:10px;">${escapeHtml(userText)}</div>
          <p style="margin:0 0 14px;font-size:13px;color:#475569;line-height:1.55;">
            המסך ננעל לאחר שעה ללא פעילות. הזן את קוד הגישה שלך לשחרור הנעילה, או התנתק כדי להיכנס בחשבון אחר.
          </p>
          <div id="bakaiIdleUnlockMount" style="margin-bottom:12px;"></div>
          <div style="font-size:11.5px;color:#64748b;margin-bottom:12px;">ניתוק אוטומטי מלא מתבצע לאחר 4 שעות ללא פעילות.</div>
          <div style="border-top:1px solid #e2e8f0;padding-top:12px;">
            <button id="bakaiIdleSwitchAcctBtn" type="button" style="width:100%;padding:11px 14px;border-radius:12px;border:1.5px solid #fca5a5;background:#fef2f2;color:#b91c1c;font-size:14px;font-weight:800;cursor:pointer;font-family:inherit;">
              🚪 התנתק והתחבר בחשבון אחר
            </button>
          </div>
        </div>
      `;
      (document.body || document.documentElement).appendChild(modal);

      const switchBtn = document.getElementById('bakaiIdleSwitchAcctBtn');
      if (switchBtn) {
        switchBtn.onclick = () => {
          switchBtn.disabled = true;
          switchBtn.textContent = 'מתנתק...';
          performIdleLogout('התנתקת מהחשבון הנעול. ניתן להתחבר כעת בחשבון אחר.');
        };
      }

      _idlePinCtrl = mount('bakaiIdleUnlockMount', {
        submitLabel: 'שחרר נעילה',
        onSubmit: async (code) => {
          let tok = '';
          try { tok = global.localStorage.getItem(IDLE_TOKEN_KEY) || ''; } catch (_) {}
          const hdrs = { 'Content-Type': 'application/json' };
          if (tok) hdrs.Authorization = `Bearer ${tok}`;
          const res = await _rawFetch(IDLE_UNLOCK_URL, {
            method: 'POST',
            credentials: 'same-origin',
            headers: hdrs,
            body: JSON.stringify({ code: String(code || '').trim() }),
          });
          const body = await res.json().catch(() => ({}));
          if (!res.ok) {
            if (res.status === 401 && res.headers.get('X-Session-Expired') === '1') {
              await performIdleLogout(body.detail || 'פג תוקף החיבור עקב 4 שעות ללא פעילות — יש להתחבר מחדש.');
              return;
            }
            throw new Error(body.detail || 'קוד גישה שגוי');
          }
          applyIdlePolicyFromAuthResponse('unlock', body);
        },
      });
      setTimeout(() => { _idlePinCtrl && _idlePinCtrl.focus(); }, 60);
    }

    function sendIdleKeepalive() {
      const st = readIdleState();
      if (!st || !st.enabled || st.locked) return;
      const now = Date.now();
      if ((now - _idleLastKeepaliveAt) < IDLE_KEEPALIVE_INTERVAL_MS) return;
      if ((now - Number(st.lastActiveAt || 0)) >= IDLE_KEEPALIVE_INTERVAL_MS) return;
      _idleLastKeepaliveAt = now;
      let tok = '';
      try { tok = global.localStorage.getItem(IDLE_TOKEN_KEY) || ''; } catch (_) {}
      const hdrs = tok ? { Authorization: `Bearer ${tok}` } : {};
      _rawFetch(IDLE_KEEPALIVE_URL, {
        method: 'POST',
        credentials: 'same-origin',
        headers: hdrs,
      }).then(async (res) => {
        if (!res) return;
        if (res.status === 401) {
          await performIdleLogout('פג תוקף החיבור עקב חוסר פעילות — יש להתחבר מחדש.');
          return;
        }
        if (res.ok) {
          const d = await res.json().catch(() => null);
          if (d) applyIdlePolicyFromAuthResponse('keepalive', d);
        }
      }).catch(() => {});
    }

    function evaluateIdleState() {
      if (_idleLogoutRunning) return;
      const st = readIdleState();
      if (!st || !st.enabled) {
        hideIdleLockOverlay();
        return;
      }
      const now = Date.now();
      const idleMs = Math.max(0, now - Number(st.lastActiveAt || now));
      const lockMs = Number(st.lockAfterMs || 3600000);
      const logoutMs = Number(st.logoutAfterMs || 14400000);
      if (logoutMs > 0 && idleMs >= logoutMs) {
        performIdleLogout('נותקת אוטומטית לאחר 4 שעות ללא פעילות.');
        return;
      }
      if (st.locked || (lockMs > 0 && idleMs >= lockMs)) {
        if (!st.locked) {
          st.locked = true;
          st.lockedAt = now;
          writeIdleState(st);
        }
        showIdleLockOverlay(st);
        return;
      }
      hideIdleLockOverlay();
      if ((now - _idleLastKeepaliveAt) >= IDLE_KEEPALIVE_INTERVAL_MS && (now - Number(st.lastActiveAt || 0)) < IDLE_KEEPALIVE_INTERVAL_MS) {
        sendIdleKeepalive();
      }
    }

    function applyIdlePolicyFromAuthResponse(kind, d) {
      if (!d || typeof d !== 'object') return;
      const pol = d.idle_policy;
      if (!pol || !pol.enabled) {
        if (pol && pol.enabled === false) {
          clearIdleState();
        }
        return;
      }
      const lockAfterMs = Math.max(60000, Number(pol.lock_after_seconds || 3600) * 1000);
      const logoutAfterMs = Math.max(lockAfterMs, Number(pol.logout_after_seconds || 14400) * 1000);
      if (d.session_token) {
        try {
          global.localStorage.setItem(IDLE_TOKEN_KEY, d.session_token);
          global.localStorage.setItem(IDLE_EXP_KEY, String(Date.now() + logoutAfterMs));
        } catch (_) {}
      }
      const cur = readIdleState();
      const userObj = d.user || {};
      const now = Date.now();
      if (kind === 'login' || kind === 'unlock' || kind === 'policy') {
        writeIdleState({
          enabled: true,
          lockAfterMs,
          logoutAfterMs,
          lastActiveAt: now,
          locked: false,
          userLabel: userObj.label || (cur && cur.userLabel) || '',
          role: userObj.role || (cur && cur.role) || '',
        });
        _idleLastKeepaliveAt = now;
        hideIdleLockOverlay();
        return;
      }
      if (kind === 'keepalive') {
        if (cur && cur.enabled) {
          writeIdleState({
            ...cur,
            enabled: true,
            lockAfterMs,
            logoutAfterMs,
            userLabel: userObj.label || cur.userLabel || '',
            role: userObj.role || cur.role || '',
          });
        }
        return;
      }
      // kind === 'me': preserve stored activity timestamp so reload/idle cannot reset timer
      if (cur && cur.enabled) {
        const idleMs = Math.max(0, now - Number(cur.lastActiveAt || now));
        const next = {
          enabled: true,
          lockAfterMs,
          logoutAfterMs,
          lastActiveAt: Number(cur.lastActiveAt || now),
          locked: Boolean(cur.locked || idleMs >= lockAfterMs),
          userLabel: userObj.label || cur.userLabel || '',
          role: userObj.role || cur.role || '',
        };
        writeIdleState(next);
        if (idleMs >= logoutAfterMs) {
          performIdleLogout('נותקת אוטומטית לאחר 4 שעות ללא פעילות.');
        } else if (next.locked) {
          showIdleLockOverlay(next);
        }
      } else {
        writeIdleState({
          enabled: true,
          lockAfterMs,
          logoutAfterMs,
          lastActiveAt: now,
          locked: false,
          userLabel: userObj.label || '',
          role: userObj.role || '',
        });
        _idleLastKeepaliveAt = now;
      }
    }

    function recordHumanActivity() {
      const st = readIdleState();
      if (!st || !st.enabled) return;
      const now = Date.now();
      const idleMs = Math.max(0, now - Number(st.lastActiveAt || now));
      if (st.locked || idleMs >= Number(st.lockAfterMs || 3600000)) {
        evaluateIdleState();
        return;
      }
      if ((now - _idleLastActivityWriteAt) < 5000) return;
      _idleLastActivityWriteAt = now;
      st.lastActiveAt = now;
      writeIdleState(st);
    }

    function startIdleListeners() {
      if (_idleTicker) return;
      ['pointerdown', 'mousedown', 'keydown', 'touchstart', 'wheel'].forEach((evt) => {
        try { document.addEventListener(evt, recordHumanActivity, { passive: true, capture: true }); } catch (_) {}
      });
      try {
        document.addEventListener('visibilitychange', () => {
          if (!document.hidden) evaluateIdleState();
        });
      } catch (_) {}
      try { global.addEventListener('focus', evaluateIdleState); } catch (_) {}
      try {
        global.addEventListener('storage', (ev) => {
          if (ev && ev.key === IDLE_STATE_KEY) evaluateIdleState();
        });
      } catch (_) {}
      _idleTicker = global.setInterval(evaluateIdleState, 15000);
      evaluateIdleState();
    }

    startIdleListeners();

    function handleIdleAuthFetchResponse(path, res) {
      if (!res) return;
      const scopeMatch = isMainScope ? path.startsWith('/api/admin/main/') : path.startsWith('/api/auth/');
      const isPolicyToggle = path.includes('/idle-security') && path.startsWith('/api/admin/farms/');
      if (!scopeMatch && !isPolicyToggle) return;

      if (path === IDLE_LOGOUT_URL) {
        clearIdleState();
        return;
      }
      if (scopeMatch && res.status === 401) {
        clearIdleState();
        return;
      }
      if (!res.ok) return;

      let kind = '';
      if (path.endsWith('/login')) kind = 'login';
      else if (path.endsWith('/unlock')) kind = 'unlock';
      else if (path.endsWith('/keepalive')) kind = 'keepalive';
      else if (path.endsWith('/me')) kind = 'me';
      else if (isPolicyToggle) kind = 'policy';
      if (!kind) return;

      res.clone().json().then((d) => {
        applyIdlePolicyFromAuthResponse(kind, d);
      }).catch(() => {});
    }

    global.BakaiIdleSecurity = {
      evaluate: evaluateIdleState,
      getState: readIdleState,
      isLocked: isIdleLockedNow,
      logoutAndSwitch: () => performIdleLogout('התנתקת מהחשבון הנעול. ניתן להתחבר כעת בחשבון אחר.'),
    };

    const origFetch = global.fetch.bind(global);
    const STORAGE_KEY = 'bakai_resilience_stats_v1';
    const RETRY_DELAYS = [450, 1100, 2300];
    const RETRY_STATUSES = new Set([408, 429, 500, 502, 503, 504]);
    const WINDOW_MS = 30 * 60 * 1000;
    const ESCALATE_THRESHOLD = 3;
    const REPORT_COOLDOWN_MS = 180 * 1000;

    function loadStats() {
      try {
        const raw = JSON.parse(global.localStorage.getItem(STORAGE_KEY) || '{}');
        return (raw && typeof raw === 'object') ? raw : {};
      } catch (_) { return {}; }
    }

    function saveStats(map) {
      try {
        const keys = Object.keys(map);
        if (keys.length > 60) {
          keys.sort((a, b) => (map[a].lastTs || 0) - (map[b].lastTs || 0))
            .slice(0, keys.length - 60)
            .forEach((k) => { delete map[k]; });
        }
        global.localStorage.setItem(STORAGE_KEY, JSON.stringify(map));
      } catch (_) {}
    }

    function extractUrlString(input) {
      if (typeof input === 'string') return input;
      if (input && typeof input.url === 'string') return input.url;
      return String(input || '');
    }

    function extractMethod(input, init) {
      if (init && init.method) return String(init.method).toUpperCase();
      if (input && typeof input === 'object' && input.method) return String(input.method).toUpperCase();
      return 'GET';
    }

    function hasHeader(input, init, name) {
      const target = name.toLowerCase();
      if (init && init.headers) {
        if (typeof init.headers.get === 'function' && init.headers.get(target)) return true;
        if (typeof init.headers === 'object') {
          for (const k of Object.keys(init.headers)) {
            if (k.toLowerCase() === target && init.headers[k]) return true;
          }
        }
      }
      if (input && input.headers && typeof input.headers.get === 'function') {
        return !!input.headers.get(target);
      }
      return false;
    }

    function normalizeEndpoint(pathname, method) {
      let clean = String(pathname || '/');
      let farmId = null;
      const fm = clean.match(/^\/api\/farms\/([^/]+)(\/.*)?$/);
      if (fm) {
        farmId = decodeURIComponent(fm[1]);
        clean = `/api/farms/{farm_id}${fm[2] || ''}`;
      }
      clean = clean
        .replace(/\/animals\/[^/]+/, '/animals/{tag}')
        .replace(/\/sessions\/[^/]+/, '/sessions/{id}')
        .replace(/\/reports\/[0-9a-f-]{8,}/i, '/reports/{id}');
      return { endpointKey: `${method} ${clean}`, farmId };
    }

    function escalateToMain({ endpointKey, farmId, errorCode, errorMessage, occurrences, retryExhausted, attempts }) {
      const headers = { 'Content-Type': 'application/json' };
      try {
        const tok = global.localStorage.getItem('bakai_session_token') || '';
        if (tok) headers.Authorization = `Bearer ${tok}`;
      } catch (_) {}
      const body = JSON.stringify({
        source: 'frontend',
        farm_id: farmId || (global.localStorage && global.localStorage.getItem('bakai_active_farm')) || null,
        endpoint: endpointKey,
        error_code: String(errorCode || ''),
        error_message: String(errorMessage || '').slice(0, 750),
        page_url: String(global.location ? (global.location.pathname + global.location.search) : ''),
        occurrences: Math.max(1, Number(occurrences || 1)),
        retry_exhausted: !!retryExhausted,
        sample_details: {
          attempts: Number(attempts || 1),
          user_agent: (global.navigator && global.navigator.userAgent) ? global.navigator.userAgent.slice(0, 180) : '',
        },
      });
      origFetch('/api/client-errors', {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: true,
        headers,
        body,
      }).catch(() => {});
    }

    function shouldSuppressEscalation(meta) {
      if (global.navigator && global.navigator.onLine === false) return true;
      if (global.document && global.document.visibilityState === 'hidden') return true;
      const ep = String(meta.endpointKey || '');
      const ec = String(meta.errorCode || '');
      const em = String(meta.errorMessage || '');
      const isGet = ep.startsWith('GET ');
      const isBgPoll = ep.includes('/state-version');
      const isNetBlip = ec === 'TypeError' || ec === 'NETWORK_ERR' || em === 'Failed to fetch' || em === 'Load failed';
      const isDeployProxy = ec === 'HTTP_502' || ec === 'HTTP_503' || ec === 'HTTP_504';
      if (isGet && isNetBlip) return true;
      if (isBgPoll && (isNetBlip || isDeployProxy)) return true;
      return false;
    }

    function recordFailure(meta) {
      if (shouldSuppressEscalation(meta)) return;
      const now = Date.now();
      const map = loadStats();
      const cur = map[meta.endpointKey] || {
        timestamps: [],
        exhaustedCount: 0,
        lastSentAt: 0,
        lastSentExhausted: false,
        pendingOcc: 0,
        lastError: '',
      };
      cur.timestamps = (Array.isArray(cur.timestamps) ? cur.timestamps : []).filter((t) => (now - t) < WINDOW_MS);
      cur.timestamps.push(now);
      cur.pendingOcc = (cur.pendingOcc || 0) + 1;
      cur.lastTs = now;
      cur.lastError = `${meta.errorCode}: ${meta.errorMessage}`;
      if (meta.retryExhausted) cur.exhaustedCount = (cur.exhaustedCount || 0) + 1;

      const burstReached = cur.timestamps.length >= ESCALATE_THRESHOLD;
      const cooldownOk = (now - (cur.lastSentAt || 0)) >= REPORT_COOLDOWN_MS;
      const upgradedToExhausted = meta.retryExhausted && !cur.lastSentExhausted;
      const shouldEscalate = meta.retryExhausted ? (cooldownOk || !cur.lastSentAt || upgradedToExhausted) : (burstReached && cooldownOk);
      if (shouldEscalate) {
        const sendOcc = Math.max(1, cur.pendingOcc || cur.timestamps.length);
        cur.lastSentAt = now;
        cur.lastSentExhausted = !!meta.retryExhausted;
        cur.pendingOcc = 0;
        escalateToMain({ ...meta, occurrences: sendOcc });
      }
      map[meta.endpointKey] = cur;
      saveStats(map);
    }

    async function shouldRetryResponse(res) {
      if (!res) return false;
      if (RETRY_STATUSES.has(res.status)) return true;
      if (res.status === 404) {
        try {
          const b = await res.clone().json();
          if (b && b.detail === 'Not Found') return true;
        } catch (_) {}
      }
      return false;
    }

    let _suppressDevicePrompt = false;
    let _devicePromptOpen = false;
    let _deviceBlockedShown = false;

    function getOrCreateDeviceId() {
      let devId = '';
      try {
        devId = (localStorage.getItem('bakai_device_id') || '').trim();
        if (!devId) {
          devId = (global.crypto && typeof global.crypto.randomUUID === 'function')
            ? global.crypto.randomUUID()
            : ('dev-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10));
          localStorage.setItem('bakai_device_id', devId);
        }
        document.cookie = 'bakai_device_id=' + encodeURIComponent(devId) + '; path=/; max-age=31536000; SameSite=Lax';
      } catch (_) {}
      return devId;
    }

    function attachDeviceHeader(input, init) {
      const devId = getOrCreateDeviceId();
      if (!devId) return [input, init];
      try {
        if (typeof Request !== 'undefined' && input instanceof Request) {
          const h = new Headers(input.headers || {});
          if (init && init.headers) {
            new Headers(init.headers).forEach((v, k) => h.set(k, v));
          }
          if (!h.has('X-Bakai-Device-Id')) h.set('X-Bakai-Device-Id', devId);
          return [input, Object.assign({}, init || {}, { headers: h })];
        }
        const h = new Headers((init && init.headers) || {});
        if (!h.has('X-Bakai-Device-Id')) h.set('X-Bakai-Device-Id', devId);
        return [input, Object.assign({}, init || {}, { headers: h })];
      } catch (_) {
        return [input, init];
      }
    }

    function showDeviceBlockedBanner(msg) {
      if (_deviceBlockedShown) return;
      _deviceBlockedShown = true;
      const box = document.createElement('div');
      box.style.cssText = 'position:fixed;inset:0;z-index:99999;background:rgba(15,23,42,0.72);display:flex;align-items:center;justify-content:center;padding:20px;direction:rtl;font-family:inherit;';
      box.innerHTML = `<div style="max-width:400px;width:100%;background:#fff;border-radius:18px;padding:24px 20px;text-align:center;box-shadow:0 20px 50px rgba(0,0,0,0.35);">
        <div style="font-size:38px;margin-bottom:8px;">🔒</div>
        <h2 style="margin:0 0 8px;color:#b91c1c;font-size:20px;">הגישה ממכשיר זה נחסמה</h2>
        <p style="margin:0 0 12px;color:#334155;font-size:14.5px;line-height:1.6;">${escapeHtml(msg || 'מנהל הרפת חסם מכשיר זה. פנה למנהל הרפת.')}</p>
        <div style="font-size:12px;color:#64748b;direction:ltr;">Device ID: ${escapeHtml(getOrCreateDeviceId())}</div>
      </div>`;
      if (document.body) document.body.appendChild(box);
    }

    function promptDeviceWorkerName(opts = {}) {
      if (_devicePromptOpen && !opts.force) return;
      _devicePromptOpen = true;
      const existing = document.getElementById('bakaiDeviceWorkerModal');
      if (existing) existing.remove();
      const curName = (opts.currentName || localStorage.getItem('bakai_worker_name') || '').trim();
      const modal = document.createElement('div');
      modal.id = 'bakaiDeviceWorkerModal';
      modal.style.cssText = 'position:fixed;inset:0;z-index:99995;background:rgba(15,23,42,0.68);display:flex;align-items:center;justify-content:center;padding:18px;direction:rtl;font-family:-apple-system,"Segoe UI",Rubik,Arial,sans-serif;';
      modal.innerHTML = `
        <div style="max-width:430px;width:100%;background:#fff;border-radius:20px;padding:22px 18px;box-shadow:0 20px 45px rgba(15,23,42,0.3);border:1.5px solid #cbd5e1;">
          <div style="font-size:28px;text-align:center;margin-bottom:6px;">👷‍♂️📱</div>
          <h2 style="margin:0 0 4px;font-size:19px;color:#1B365D;text-align:center;">מי משתמש בטלפון הזה?</h2>
          <div style="font-size:14px;color:#2f6f57;font-weight:700;text-align:center;margin-bottom:10px;">Who is using this phone? · คุณชื่ออะไร?</div>
          <p style="margin:0 0 12px;font-size:13px;color:#475569;text-align:center;line-height:1.5;">
            השם יישמר קבוע במכשיר זה ויופיע ליד כל פעולה או שקילה שתבצע.<br/>
            <span style="font-size:12px;color:#64748b;">บันทึกชื่อครั้งเดียวสำหรับโทรศัพท์เครื่องนี้</span>
          </p>
          <input id="bakaiDevWorkerInp" type="text" value="${escapeHtml(curName)}" placeholder="הקלד שם מלא · Full Name · ชื่อของคุณ"
            style="width:100%;box-sizing:border-box;padding:13px 12px;font-size:18px;font-weight:700;border:2px solid #94a3b8;border-radius:12px;margin-bottom:10px;text-align:right;font-family:inherit;" />
          <div id="bakaiDevWorkerErr" style="min-height:18px;font-size:12.5px;color:#b91c1c;font-weight:700;margin-bottom:8px;text-align:center;"></div>
          <button id="bakaiDevWorkerBtn" type="button"
            style="width:100%;padding:14px;font-size:17px;font-weight:800;border:none;border-radius:12px;background:#1B365D;color:#fff;cursor:pointer;font-family:inherit;">
            שמור והמשך · Save · บันทึก
          </button>
        </div>
      `;
      (document.body || document.documentElement).appendChild(modal);
      const inp = document.getElementById('bakaiDevWorkerInp');
      const btn = document.getElementById('bakaiDevWorkerBtn');
      const errEl = document.getElementById('bakaiDevWorkerErr');
      if (inp) setTimeout(() => inp.focus(), 60);

      async function saveWorker() {
        const name = (inp ? inp.value : '').trim();
        if (name.length < 2) {
          if (errEl) errEl.textContent = 'נא להקליד שם (לפחות 2 תווים) · กรุณาใส่ชื่อ';
          return;
        }
        if (btn) { btn.disabled = true; btn.textContent = 'שומר...'; }
        try {
          const tok = localStorage.getItem('bakai_session_token') || '';
          const h = { 'Content-Type': 'application/json', 'X-Bakai-Device-Id': getOrCreateDeviceId() };
          if (tok) h.Authorization = 'Bearer ' + tok;
          const r = await origFetch('/api/auth/register-device', {
            method: 'POST', credentials: 'same-origin', headers: h,
            body: JSON.stringify({ worker_name: name, device_id: getOrCreateDeviceId(), farm_id: opts.farmId || getUrlFarm() || '' }),
          });
          const body = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(body.detail || 'שגיאה בשמירה');
          localStorage.setItem('bakai_worker_name', name);
          modal.remove();
          _devicePromptOpen = false;
          if (typeof opts.onSaved === 'function') opts.onSaved(name);
          else global.location.reload();
        } catch (ex) {
          if (errEl) errEl.textContent = ex.message || 'שגיאה בשמירה';
          if (btn) { btn.disabled = false; btn.textContent = 'שמור והמשך · Save · บันทึก'; }
        }
      }
      if (btn) btn.onclick = saveWorker;
      if (inp) inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') saveWorker(); });
    }

    async function handleAuthDeviceCheck(path, res) {
      if (!res) return;
      if (res.status === 403) {
        try {
          const b = await res.clone().json();
          if (b && b.detail && String(b.detail).includes('נחסם')) {
            showDeviceBlockedBanner(b.detail);
          }
        } catch (_) {}
        return;
      }
      if (!res.ok || (path !== '/api/auth/me' && path !== '/api/auth/login') || _suppressDevicePrompt || global._bakaiSuppressDevPrompt) return;
      try {
        const d = await res.clone().json();
        const u = d && d.user;
        if (!u || u.role !== 'farm_worker') return;
        if (u.auto_worker_name) {
          const n = String(u.device_worker_name || u.label || '').trim();
          if (n) localStorage.setItem('bakai_worker_name', n);
          return;
        }
        if (u.device_worker_name) {
          localStorage.setItem('bakai_worker_name', u.device_worker_name);
          return;
        }
        const savedLocal = (localStorage.getItem('bakai_worker_name') || '').trim();
        if (savedLocal.length >= 2 && !global._bakaiAutoSyncedDev) {
          global._bakaiAutoSyncedDev = true;
          const tok = localStorage.getItem('bakai_session_token') || '';
          const h = { 'Content-Type': 'application/json', 'X-Bakai-Device-Id': getOrCreateDeviceId() };
          if (tok) h.Authorization = 'Bearer ' + tok;
          origFetch('/api/auth/register-device', {
            method: 'POST', credentials: 'same-origin', headers: h,
            body: JSON.stringify({ worker_name: savedLocal, device_id: getOrCreateDeviceId(), farm_id: u.farm_id || '' }),
          }).catch(() => {});
          return;
        }
        promptDeviceWorkerName({ farmId: u.farm_id || '' });
      } catch (_) {}
    }

    async function fetchWithRetry(input, init) {
      let urlObj = null;
      try {
        urlObj = new URL(extractUrlString(input), global.location.origin);
      } catch (_) {
        return origFetch(input, init);
      }
      const sameOrigin = urlObj.origin === global.location.origin;
      const path = urlObj.pathname || '';
      const method = extractMethod(input, init);
      if (sameOrigin) {
        [input, init] = attachDeviceHeader(input, init);
        const isAuthOrPolicy = path.startsWith('/api/auth/')
          || path.startsWith('/api/admin/main/')
          || path === '/api/health';
        if (path.startsWith('/api/') && !isAuthOrPolicy && isIdleLockedNow()) {
          evaluateIdleState();
          throw new Error('מערכת נעולה עקב חוסר פעילות — יש להזין קוד לשחרור');
        }
      }
      const isExcluded = !sameOrigin
        || !path.startsWith('/api/')
        || path.startsWith('/api/client-errors')
        || path.startsWith('/api/auth/')
        || path === '/api/health'
        || path.includes('/ingest')
        || path.includes('/chat/transcribe')
        || hasHeader(input, init, 'X-Bakai-No-Retry')
        || (init && init.body && typeof FormData !== 'undefined' && init.body instanceof FormData);

      const allowRetry = !isExcluded && (method === 'GET' || method === 'HEAD' || hasHeader(input, init, 'X-Bakai-Retry'));
      if (!allowRetry) {
        const directRes = await origFetch(input, init);
        if (sameOrigin) {
          handleAuthDeviceCheck(path, directRes);
          handleIdleAuthFetchResponse(path, directRes);
        }
        return directRes;
      }

      const { endpointKey, farmId } = normalizeEndpoint(path, method);
      const maxRetries = RETRY_DELAYS.length;
      let lastErr = null;
      let lastRes = null;

      for (let attempt = 0; attempt <= maxRetries; attempt++) {
        if (init && init.signal && init.signal.aborted) {
          throw new DOMException('Aborted', 'AbortError');
        }
        try {
          const reqArg = (typeof Request !== 'undefined' && input instanceof Request) ? input.clone() : input;
          const res = await origFetch(reqArg, init);
          if (sameOrigin) handleIdleAuthFetchResponse(path, res);
          if (res.ok || res.status === 401 || res.status === 403 || res.status === 400 || res.status === 422) {
            return res;
          }
          const retryable = await shouldRetryResponse(res);
          lastRes = res;
          let detail = res.statusText || `HTTP ${res.status}`;
          try {
            const b = await res.clone().json();
            if (b && b.detail) detail = b.detail;
          } catch (_) {}

          if (!retryable) {
            return res;
          }
          const isFinal = attempt >= maxRetries;
          recordFailure({
            endpointKey,
            farmId,
            errorCode: `HTTP_${res.status}`,
            errorMessage: detail,
            retryExhausted: isFinal,
            attempts: attempt + 1,
          });
          if (isFinal) return res;
        } catch (err) {
          if (err && err.name === 'AbortError') throw err;
          lastErr = err;
          const isFinal = attempt >= maxRetries;
          recordFailure({
            endpointKey,
            farmId,
            errorCode: (err && err.name) || 'NETWORK_ERR',
            errorMessage: (err && err.message) || 'Network error',
            retryExhausted: isFinal,
            attempts: attempt + 1,
          });
          if (isFinal) throw err;
        }
        const waitMs = RETRY_DELAYS[attempt] + Math.floor(Math.random() * 180);
        await new Promise((resolve) => setTimeout(resolve, waitMs));
      }
      if (lastRes) return lastRes;
      throw lastErr || new Error('Request failed');
    }

    global.fetch = fetchWithRetry;
    global.BakaiResilience = {
      fetchWithRetry,
      getStats: loadStats,
      reportFailure: (endpoint, code, message, farmId = null) => {
        recordFailure({
          endpointKey: String(endpoint || 'CUSTOM'),
          farmId,
          errorCode: String(code || 'CLIENT_ERR'),
          errorMessage: String(message || 'Failure'),
          retryExhausted: true,
          attempts: 1,
        });
      },
    };
  }

  installResilienceLayer();

  async function consumeUrlCode(opts = {}) {
    const farmId = (opts && opts.farmId ? String(opts.farmId) : getUrlFarm() || '').trim();
    const confirmReplaceManager = opts.confirmReplaceManager !== false;
    let urlCode = '';
    try {
      const sp = new URLSearchParams(global.location.search);
      urlCode = (sp.get('code') || '').trim();
      if (urlCode) {
        sp.delete('code');
        const nextQs = sp.toString();
        const nextUrl = global.location.pathname + (nextQs ? `?${nextQs}` : '') + (global.location.hash || '');
        global.history.replaceState({}, '', nextUrl);
      }
    } catch (_) {}
    if (!urlCode) return { hasCode: false, ok: true };

    if (confirmReplaceManager) {
      try {
        global._bakaiSuppressDevPrompt = true;
        const tok = localStorage.getItem('bakai_session_token') || '';
        const h = tok ? { Authorization: `Bearer ${tok}` } : {};
        const meRes = await fetch('/api/auth/me', { credentials: 'same-origin', headers: h });
        global._bakaiSuppressDevPrompt = false;
        if (meRes.ok) {
          const meNow = await meRes.json().catch(() => null);
          const u = meNow && meNow.user;
          if (u && (u.role === 'super_admin' || u.role === 'farm_admin')) {
            const roleHe = u.role === 'super_admin' ? 'מנהל-על' : 'מנהל רפת';
            const replace = global.confirm(
              `אתה כבר מחובר במכשיר זה כ־"${u.label}" (${roleHe}).\n` +
              `הקישור שנפתח שייך לקוד גישה של משתמש אחר.\n\n` +
              `אישור = להתחבר עם הקוד מהקישור (תאבד את הרשאת ה${roleHe})\n` +
              `ביטול = להישאר מחובר כ${roleHe}`
            );
            if (!replace) {
              if (meNow.session_token) {
                localStorage.setItem('bakai_session_token', meNow.session_token);
                localStorage.setItem('bakai_session_exp', String(Date.now() + 30 * 24 * 3600 * 1000));
              }
              return { hasCode: true, ok: true, keptManager: true, auth: meNow };
            }
          }
        }
      } catch (_) {}
    }

    try {
      const payload = farmId ? { code: urlCode, farm_id: farmId } : { code: urlCode };
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        return { hasCode: true, ok: false, error: body.detail || 'קוד גישה בקישור שגוי או פג תוקף' };
      }
      if (body.session_token) {
        localStorage.setItem('bakai_session_token', body.session_token);
        localStorage.setItem('bakai_session_exp', String(Date.now() + 30 * 24 * 3600 * 1000));
      }
      return { hasCode: true, ok: true, auth: body };
    } catch (err) {
      return { hasCode: true, ok: false, error: (err && err.message) || 'שגיאת רשת בהתחברות מהקישור' };
    }
  }

  function getDeviceId() {
    try {
      let d = (localStorage.getItem('bakai_device_id') || '').trim();
      if (!d) {
        d = (global.crypto && typeof global.crypto.randomUUID === 'function')
          ? global.crypto.randomUUID()
          : ('dev-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10));
        localStorage.setItem('bakai_device_id', d);
      }
      document.cookie = 'bakai_device_id=' + encodeURIComponent(d) + '; path=/; max-age=31536000; SameSite=Lax';
      return d;
    } catch (_) {
      return '';
    }
  }

  getDeviceId();
  global.BakaiPinGate = { mount, consumeUrlCode, getDeviceId };
  global.BakaiFarmLock = { getUrlFarm, isFarmAllowed, mismatchMessage, showLockBadge };
})(window);
