/* BakAI-II Per-App PWA Service Worker Registration & Install Prompt Helper */
(function () {
  function detectScope() {
    const p = window.location.pathname || '/';
    const prefixes = [
      '/app/treatments/manage',
      '/app/treatments',
      '/app/vet',
      '/app/insem',
      '/app/mating',
      '/app/cowcard',
      '/app/noa-outbox',
      '/app/milk-tests',
      '/app/security',
    ];
    for (const pre of prefixes) {
      if (p === pre || p.startsWith(pre + '/')) {
        const sc = pre === '/app/treatments/manage' ? '/app/treatments/manage' : pre + '/';
        return { sw: pre + '/sw.js', scope: sc };
      }
    }
    return { sw: '/sw.js', scope: '/' };
  }

  let _deferredPrompt = null;
  let _installBtn = null;

  function isStandalone() {
    return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
      window.navigator.standalone === true;
  }

  function registerSw() {
    if (!('serviceWorker' in navigator)) return;
    const cfg = detectScope();
    const hadController = !!navigator.serviceWorker.controller;
    let reloaded = false;
    navigator.serviceWorker.addEventListener('controllerchange', function () {
      if (hadController && !reloaded) {
        reloaded = true;
        window.location.reload();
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
    const ua = navigator.userAgent || '';
    const isIOS = /iPhone|iPad|iPod/i.test(ua);
    if (isIOS) {
      alert('התקנה באייפון / אייפד:\n1. לחץ על כפתור השיתוף בדפדפן (ריבוע עם חץ למעלה)\n2. בחר "הוסף למסך הבית" (Add to Home Screen)\n3. לחץ "הוסף".');
    } else {
      alert('להתקנת האפליקציה על המכשיר:\nפתח את תפריט הדפדפן (⋮ בצד) ובחר "התקן אפליקציה" או "הוסף למסך הבית".');
    }
  }

  async function triggerInstall() {
    if (_deferredPrompt) {
      _deferredPrompt.prompt();
      try {
        const choice = await _deferredPrompt.userChoice;
        if (choice && choice.outcome === 'accepted' && _installBtn) {
          _installBtn.style.display = 'none';
        }
      } catch {}
      _deferredPrompt = null;
      return;
    }
    showInstallHelp();
  }

  function ensureInstallButton() {
    if (isStandalone()) return;
    if (document.getElementById('bakaiPwaInstallBtn')) return;
    const qs = new URLSearchParams(window.location.search);
    if (qs.get('embed') === '1') return;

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
    btn.style.cssText = 'border:1px solid #10b981;background:#ecfdf5;color:#065f46;font-weight:800;font-size:12px;padding:6px 10px;border-radius:9px;cursor:pointer;display:inline-flex;align-items:center;gap:4px;';
    btn.textContent = '📲 התקן אפליקציה';
    btn.addEventListener('click', triggerInstall);
    host.appendChild(btn);
    _installBtn = btn;
  }

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    _deferredPrompt = e;
    ensureInstallButton();
    if (_installBtn) _installBtn.style.display = 'inline-flex';
  });

  window.addEventListener('appinstalled', function () {
    _deferredPrompt = null;
    if (_installBtn) _installBtn.style.display = 'none';
  });

  registerSw();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', ensureInstallButton);
  } else {
    ensureInstallButton();
  }
})();
