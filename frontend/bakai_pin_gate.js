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
    let statusKind = statusMsg ? 'error' : ''; // '' | 'busy' | 'error'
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
            <button type="button" class="bpg-alpha-btn">כניסה</button>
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

    function escapeHtml(s) {
      return String(s ?? '').replace(/[&<>"']/g, (c) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
      }[c]));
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

  global.BakaiPinGate = { mount };
  global.BakaiFarmLock = { getUrlFarm, isFarmAllowed, mismatchMessage, showLockBadge };
})(window);
