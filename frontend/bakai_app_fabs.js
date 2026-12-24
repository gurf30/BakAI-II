/* BakAI-II G-Standard Floating Bottom Corner Buttons (תקן בקאי)
 * - Home FAB: bottom-right (52x52), gray/disabled when at app Home, Dairy Navy (#1B365D) everywhere else.
 * - "+" FAB: bottom-left (52x52), Dairy Cobalt (#2563EB), triggers context-aware primary creation action.
 * Loaded synchronously (no defer) + auto-mounts safety Home FAB on DOMContentLoaded so it is NEVER missing.
 */
(function () {
  let _cfg = {};
  let _configured = false;

  function ensureStyles() {
    if (document.getElementById('bakaiFabStyle')) return;
    const st = document.createElement('style');
    st.id = 'bakaiFabStyle';
    st.textContent = `
      .bakai-fab {
        position: fixed;
        bottom: calc(16px + env(safe-area-inset-bottom, 0px));
        z-index: 95;
        width: 52px; height: 52px; border-radius: 50%; border: none;
        display: flex; align-items: center; justify-content: center;
        box-shadow: 0 6px 18px rgba(27,54,93,0.28);
        transition: transform 0.12s, background-color 0.15s;
        color: #ffffff; cursor: pointer; pointer-events: auto;
      }
      .bakai-fab:active:not(:disabled) { transform: scale(0.93); }
      .bakai-fab-home { right: 16px; background: #1B365D; }
      .bakai-fab-home.is-home { background: #cbd5e1; cursor: default; box-shadow: 0 2px 8px rgba(0,0,0,0.12); }
      .bakai-fab-add { left: 16px; background: #2563EB; }
      body.bakai-drawer-open .bakai-fab,
      body:has(.drawer.open) .bakai-fab { display: none !important; }
      @media print { .bakai-fab { display: none !important; } }
    `;
    document.head.appendChild(st);
  }

  function renderButtons() {
    if (!document.body) return;
    ensureStyles();
    let homeBtn = document.getElementById('bakaiFabHomeBtn');
    let addBtn = document.getElementById('bakaiFabAddBtn');

    if (_cfg.hideHome) {
      if (homeBtn) homeBtn.style.display = 'none';
    } else {
      if (!homeBtn) {
        homeBtn = document.createElement('button');
        homeBtn.id = 'bakaiFabHomeBtn';
        homeBtn.type = 'button';
        homeBtn.className = 'bakai-fab bakai-fab-home no-print';
        homeBtn.innerHTML = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5 12 3l9 7.5"/><path d="M5 10v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V10"/></svg>';
        homeBtn.addEventListener('click', function () {
          if (_cfg.isHome) return;
          if (typeof _cfg.onHome === 'function') _cfg.onHome();
          else window.location.href = '/';
        });
        document.body.appendChild(homeBtn);
      }
      homeBtn.style.display = 'flex';
      const atHome = !!_cfg.isHome;
      homeBtn.disabled = atHome;
      homeBtn.classList.toggle('is-home', atHome);
      homeBtn.title = _cfg.homeTitle || 'חזרה למסך הבית של האפליקציה';
      homeBtn.setAttribute('aria-label', homeBtn.title);
    }

    if (_cfg.hideAdd || (!_configured && typeof _cfg.onAdd !== 'function')) {
      if (addBtn) addBtn.style.display = 'none';
    } else {
      if (!addBtn) {
        addBtn = document.createElement('button');
        addBtn.id = 'bakaiFabAddBtn';
        addBtn.type = 'button';
        addBtn.className = 'bakai-fab bakai-fab-add no-print';
        addBtn.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14"/><path d="M5 12h14"/></svg>';
        addBtn.addEventListener('click', function () {
          if (typeof _cfg.onAdd === 'function') _cfg.onAdd();
        });
        document.body.appendChild(addBtn);
      }
      addBtn.style.display = 'flex';
      addBtn.title = _cfg.addTitle || 'הוסף';
      addBtn.setAttribute('aria-label', addBtn.title);
    }
  }

  window.initBakaiFabs = function (cfg) {
    _configured = true;
    _cfg = { ..._cfg, ...(cfg || {}) };
    if (document.body) renderButtons();
    else document.addEventListener('DOMContentLoaded', renderButtons);
  };

  window.updateBakaiFabsState = function (patch) {
    _cfg = { ..._cfg, ...(patch || {}) };
    renderButtons();
  };

  function syncDrawerState() {
    if (!document.body) return;
    document.body.classList.toggle('bakai-drawer-open', !!document.querySelector('.drawer.open'));
  }

  function observeDrawers() {
    if (typeof MutationObserver === 'undefined' || !document.body) return;
    document.querySelectorAll('.drawer').forEach(function (el) {
      if (el.dataset.bakaiFabObserved) return;
      el.dataset.bakaiFabObserved = '1';
      new MutationObserver(syncDrawerState).observe(el, { attributes: true, attributeFilter: ['class'] });
    });
    syncDrawerState();
  }

  // Guarantee Home FAB renders even before/if an app completes async bootstrap
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      if (!document.getElementById('bakaiFabHomeBtn') && !_cfg.hideHome) renderButtons();
      observeDrawers();
    });
  } else {
    renderButtons();
    observeDrawers();
  }
})();
