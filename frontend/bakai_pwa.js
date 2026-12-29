/* BakAI-II Per-App PWA Service Worker Registration & Guided Install Helper */
(function () {
  function detectScope() {
    const p = window.location.pathname || '/';
    const mCustom = p.match(/^\/app\/custom\/([^/]+)\/([^/]+)/);
    if (mCustom) {
      const base = `/app/custom/${mCustom[1]}/${mCustom[2]}`;
      return { sw: `${base}/sw.js`, scope: base, appKey: base };
    }
    const prefixes = [
      '/app/treatments/manage',
      '/app/treatments',
      '/app/vet',
      '/app/insem',
      '/app/mating',
      '/app/cowcard',
      '/app/noa-outbox',
      '/app/milk-tests',
      '/app/hoof',
      '/app/worker',
      '/app/chat',
      '/app/security',
      '/app/bakai-main',
    ];
    for (const pre of prefixes) {
      if (p === pre || p.startsWith(pre + '/')) {
        const sc = pre === '/app/treatments/manage' ? '/app/treatments/manage' : pre + '/';
        return { sw: pre + '/sw.js', scope: sc, appKey: pre };
      }
    }
    return { sw: '/sw.js', scope: '/', appKey: 'main' };
  }

  let _deferredPrompt = null;
  let _installBtn = null;
  let _installBanner = null;
  const _ua = navigator.userAgent || '';
  const _isIOS = /iPhone|iPad|iPod/i.test(_ua);

  function isStandalone() {
    return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
      window.navigator.standalone === true;
  }

  function notifyPwaState() {
    try {
      window.dispatchEvent(new CustomEvent('bakai:pwa-state', {
        detail: {
          standalone: isStandalone(),
          canOneTap: !!_deferredPrompt,
          isIOS: _isIOS,
        },
      }));
    } catch {}
  }

  function registerSw() {
    if (!('serviceWorker' in navigator)) return;
    const cfg = detectScope();
    const hadController = !!navigator.serviceWorker.controller;
    let reloaded = false;
    function tryReloadForUpdate() {
      if (reloaded) return;
      const drawerOpen = !!document.getElementById('aiDrawer')?.classList.contains('open');
      if (drawerOpen || window.__bakaiChatSending || window.__bakaiVoiceCallActive) {
        setTimeout(tryReloadForUpdate, 5000);
        return;
      }
      reloaded = true;
      window.location.reload();
    }
    navigator.serviceWorker.addEventListener('controllerchange', function () {
      if (hadController && !reloaded) {
        tryReloadForUpdate();
      }
    });
    navigator.serviceWorker.register(cfg.sw, { scope: cfg.scope, updateViaCache: 'none' }).then(function (reg) {
      try { reg.update(); } catch {}
      document.addEventListener('visibilitychange', function () {
        if (!document.hidden) { try { reg.update(); } catch {} }
      });
    }).catch(() => {});
  }

  function showInstallHelp() {
    const cfg = detectScope();
    if (_isIOS) {
      alert('התקנה באייפון / אייפד (Safari):\n1. לחץ על כפתור השיתוף למטה/למעלה (ריבוע עם חץ ↑)\n2. גלול ובחר "הוסף למסך הבית" (Add to Home Screen)\n3. לחץ "הוסף" (Add).');
    } else if (isStandalone() && cfg.appKey !== 'main') {
      alert('נפתחת מתוך חלון האפליקציה הראשית BakAI-II.\nכדי להתקין את האפליקציה הזו כאייקון נפרד:\n1. לחץ בתפריט ⋮ למעלה ← "פתח ב-Chrome" (Open in Chrome) — או העתק קישור והדבק בדפדפן.\n2. בדפדפן הרגיל לחץ על כפתור ההתקנה (בסרגל הכתובת או תפריט ⋮ ← התקן אפליקציה).');
    } else {
      alert('להתקנת האפליקציה על המכשיר:\n• בטלפון (Chrome): פתח תפריט (⋮ בצד) ← "התקן אפליקציה" / "הוסף למסך הבית".\n• במחשב (Chrome/Edge): לחץ על אייקון ההתקנה בצד שורת הכתובת למעלה, או תפריט ⋮ ← "שמור ושתף" ← "התקן...".');
    }
  }

  async function triggerInstall() {
    if (_deferredPrompt) {
      _deferredPrompt.prompt();
      try {
        const choice = await _deferredPrompt.userChoice;
        if (choice && choice.outcome === 'accepted') {
          if (_installBtn) _installBtn.style.display = 'none';
          if (_installBanner) _installBanner.remove();
        }
      } catch {}
      _deferredPrompt = null;
      notifyPwaState();
      return true;
    }
    showInstallHelp();
    return false;
  }

  function ensureInstallButton() {
    if (isStandalone()) return;
    if (document.getElementById('bakaiPwaInstallBtn')) return;
    const qs = new URLSearchParams(window.location.search);
    if (qs.get('embed') === '1') return;
    const cfg = detectScope();
    if (cfg.appKey === 'main' && document.getElementById('mainInstallBanner')) {
      /* Main screen renders its own dedicated mobile install card */
      ensureInstallBannerIfRequested();
      return;
    }

    const host =
      document.querySelector('.hdr-tools') ||
      document.querySelector('.topbar-actions') ||
      document.querySelector('.search-bar') ||
      document.querySelector('.topbar > div:last-child') ||
      document.querySelector('header > div:last-child');
    if (!host) {
      if (!window.__bakaiPwaRetry) {
        window.__bakaiPwaRetry = true;
        setTimeout(ensureInstallButton, 700);
      }
      return;
    }

    const btn = document.createElement('button');
    btn.id = 'bakaiPwaInstallBtn';
    btn.type = 'button';
    btn.className = 'btn no-print';
    btn.style.cssText = 'border:1px solid #2563EB;background:#EFF4FA;color:#1B365D;font-weight:800;font-size:12px;padding:6px 10px;border-radius:9px;cursor:pointer;display:inline-flex;align-items:center;gap:4px;';
    btn.textContent = '📲 התקן אפליקציה';
    btn.addEventListener('click', triggerInstall);
    host.appendChild(btn);
    _installBtn = btn;
    ensureInstallBannerIfRequested();
  }

  function copyUrlFromBanner(btn) {
    const cleanUrl = window.location.href;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(cleanUrl).then(() => {
        btn.textContent = '✓ הועתק — הדבק ב-Chrome / Safari';
        setTimeout(() => { btn.textContent = '📋 העתק קישור לדפדפן'; }, 2400);
      }).catch(() => prompt('העתק קישור לפתיחה בדפדפן:', cleanUrl));
    } else {
      prompt('העתק קישור לפתיחה בדפדפן:', cleanUrl);
    }
  }

  function refreshBannerText() {
    if (!_installBanner) return;
    const sub = _installBanner.querySelector('[data-pwa-sub]');
    const cta = _installBanner.querySelector('[data-pwa-cta]');
    const copyBtn = _installBanner.querySelector('[data-pwa-copy]');
    if (!sub || !cta) return;
    const cfg = detectScope();
    if (_deferredPrompt) {
      sub.textContent = 'מוכן להתקנה! לחץ על הכפתור להוספת האייקון למסך הבית.';
      cta.textContent = '📲 התקן עכשיו';
      if (copyBtn) copyBtn.style.display = 'none';
    } else if (isStandalone()) {
      sub.textContent = cfg.appKey === 'main'
        ? 'הדף הראשי כבר מותקן על שרת זה — לעדכון אייקון הסר את ההתקנה הישנה (⋮ ← הסר) והתקן מחדש בדפדפן.'
        : 'נפתח מתוך חלון BakAI-II הראשי — כדי להתקין כאייקון נפרד: תפריט ⋮ למעלה ← "פתח ב-Chrome" (או העתק קישור לדפדפן).';
      cta.textContent = '📲 איך מתקינים?';
      if (copyBtn) copyBtn.style.display = 'inline-block';
    } else if (_isIOS) {
      sub.textContent = 'באייפון (Safari): לחץ על שיתוף (↑) ואז "הוסף למסך הבית".';
      cta.textContent = 'איך מתקינים?';
      if (copyBtn) copyBtn.style.display = 'none';
    } else {
      sub.textContent = 'להתקנה: לחץ על אייקון ההתקנה שבשורת הכתובת בצד, או תפריט דפדפן (⋮) ← "התקן אפליקציה".';
      cta.textContent = '📲 הוראות התקנה';
      if (copyBtn) copyBtn.style.display = 'inline-block';
    }
  }

  function ensureInstallBannerIfRequested() {
    const qs = new URLSearchParams(window.location.search);
    if (qs.get('install') !== '1' || qs.get('embed') === '1') return;
    if (_installBanner) {
      refreshBannerText();
      return;
    }

    const appTitle = (document.title || 'האפליקציה').replace(/^BakAI-II\s*\|\s*/i, '').trim();
    const wrap = document.createElement('div');
    wrap.id = 'bakaiGuidedInstallBanner';
    wrap.className = 'no-print';
    wrap.dir = 'rtl';
    wrap.style.cssText = 'position:sticky;top:0;z-index:250;background:linear-gradient(135deg,#1B365D,#2B4C7E);color:#fff;padding:10px 14px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;box-shadow:0 6px 20px rgba(0,0,0,0.22);font-family:Heebo,system-ui,Arial,sans-serif;';
    wrap.innerHTML =
      '<div style="display:flex;flex-direction:column;gap:2px;min-width:190px;flex:1;">' +
        '<div style="font-weight:800;font-size:14px;">📲 התקנת ' + appTitle.replace(/[<>&]/g, '') + ' למסך הבית</div>' +
        '<div data-pwa-sub style="font-size:12px;opacity:0.92;"></div>' +
      '</div>' +
      '<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">' +
        '<button type="button" data-pwa-cta style="background:#ffffff;color:#1B365D;border:none;border-radius:10px;padding:8px 14px;font-weight:800;font-size:13px;cursor:pointer;font-family:inherit;"></button>' +
        '<button type="button" data-pwa-copy style="background:rgba(255,255,255,0.16);color:#fff;border:1px solid rgba(255,255,255,0.35);border-radius:10px;padding:8px 11px;font-weight:700;font-size:12px;cursor:pointer;font-family:inherit;">📋 העתק קישור לדפדפן</button>' +
        '<button type="button" data-pwa-close aria-label="סגור" style="background:rgba(255,255,255,0.18);color:#fff;border:none;border-radius:8px;width:30px;height:30px;font-size:15px;font-weight:700;cursor:pointer;">✕</button>' +
      '</div>';

    wrap.querySelector('[data-pwa-cta]').addEventListener('click', triggerInstall);
    wrap.querySelector('[data-pwa-copy]').addEventListener('click', function () { copyUrlFromBanner(this); });
    wrap.querySelector('[data-pwa-close]').addEventListener('click', function () {
      wrap.remove();
      _installBanner = null;
    });
    if (document.body) {
      document.body.insertBefore(wrap, document.body.firstChild);
      _installBanner = wrap;
      refreshBannerText();
    }
  }

  window.bakaiPwa = {
    isStandalone,
    isIOS: () => _isIOS,
    canOneTapInstall: () => !!_deferredPrompt,
    triggerInstall,
    showInstallHelp,
  };

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    _deferredPrompt = e;
    ensureInstallButton();
    if (_installBtn) _installBtn.style.display = 'inline-flex';
    refreshBannerText();
    notifyPwaState();
  });

  window.addEventListener('appinstalled', function () {
    _deferredPrompt = null;
    if (_installBtn) _installBtn.style.display = 'none';
    if (_installBanner) {
      _installBanner.remove();
      _installBanner = null;
    }
    notifyPwaState();
  });

  registerSw();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      ensureInstallButton();
      ensureInstallBannerIfRequested();
      notifyPwaState();
    });
  } else {
    ensureInstallButton();
    ensureInstallBannerIfRequested();
    notifyPwaState();
  }
})();
