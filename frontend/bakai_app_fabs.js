/* BakAI-II G-Standard Floating Bottom Corner Buttons (תקן בקאי)
 * - App Home FAB: bottom-right (right: 16, 52x52), gray/disabled when at app Home, Dairy Navy (#1B365D) everywhere else.
 * - Portal Home FAB: beside App Home FAB (right: 76, 52x52), Deep Teal (#0F766E), jumps farm_worker -> Worker Portal, admins -> Main Portal.
 * - "+" FAB: bottom-left (left: 16, 52x52), Dairy Cobalt (#2563EB), triggers context-aware primary creation action.
 */
(function () {
  let _cfg = {};
  let _configured = false;
  let _mePromise = null;
  let _meInfo = null;

  function normFarm(raw) {
    const f = String(raw || '').trim();
    return f === '320013' ? '0320013' : f;
  }

  function isEmbeddedOrShare() {
    try {
      const qs = new URLSearchParams(window.location.search);
      if (qs.get('share') || qs.get('vet_share') || qs.get('embed') === '1') return true;
      if (window.top && window.top !== window.self) return true;
    } catch (_) {}
    return false;
  }

  function isAtPortalRoot(role) {
    const p = window.location.pathname || '/';
    if (p === '/' || p === '/index.html') return true;
    if (p.startsWith('/app/bakai-main')) return true;
    if (p.startsWith('/app/worker') && role === 'farm_worker') return true;
    return false;
  }

  function fetchMeOnce() {
    if (_mePromise) return _mePromise;
    _mePromise = (async () => {
      try {
        const headers = {};
        const tok = localStorage.getItem('bakai_session_token') || '';
        if (tok) headers.Authorization = 'Bearer ' + tok;
        const r = await fetch('/api/auth/me', { credentials: 'include', headers });
        if (!r.ok) return null;
        const d = await r.json().catch(() => null);
        if (d && d.user) {
          _meInfo = { role: d.user.role || '', farmId: normFarm(d.user.farm_id || d.default_farm_id || '') };
          try { sessionStorage.setItem('bakai_fab_me', JSON.stringify(_meInfo)); } catch (_) {}
          return _meInfo;
        }
      } catch (_) {}
      return null;
    })();
    return _mePromise;
  }

  function getCachedMe() {
    if (_meInfo) return _meInfo;
    try {
      const raw = sessionStorage.getItem('bakai_fab_me');
      if (raw) {
        const p = JSON.parse(raw);
        if (p && p.role) return p;
      }
    } catch (_) {}
    return null;
  }

  async function navigateToPortal() {
    const info = getCachedMe() || await fetchMeOnce();
    const qs = new URLSearchParams(window.location.search);
    const fid = normFarm(qs.get('farm') || (info && info.farmId) || localStorage.getItem('bakai_active_farm') || '');
    const role = (info && info.role) || '';
    const p = window.location.pathname || '/';

    if (!info && p.startsWith('/app/avidan')) {
      window.location.href = '/app/avidan/';
      return;
    }
    if (role === 'farm_worker') {
      window.location.href = '/app/worker/' + (fid ? `?farm=${encodeURIComponent(fid)}` : '');
      return;
    }
    window.location.href = '/' + (fid ? `?farm=${encodeURIComponent(fid)}` : '');
  }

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
      .bakai-fab-portal {
        right: 76px; background: #0F766E;
        flex-direction: column; gap: 2px; padding-top: 2px;
        box-shadow: 0 6px 18px rgba(15,118,110,0.32);
      }
      .bakai-fab-portal.portal-solo { right: 16px; }
      .bakai-fab-portal-lbl {
        font-size: 9px; font-weight: 900; line-height: 1; letter-spacing: -0.02em;
        font-family: inherit;
      }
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
    let portalBtn = document.getElementById('bakaiFabPortalBtn');
    let addBtn = document.getElementById('bakaiFabAddBtn');

    const homeHidden = !!_cfg.hideHome;
    if (homeHidden) {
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

    const cached = getCachedMe();
    const cachedRole = (cached && cached.role) || '';
    const skipPortal = !!_cfg.hidePortal || isEmbeddedOrShare() || isAtPortalRoot(cachedRole);
    if (skipPortal) {
      if (portalBtn) portalBtn.style.display = 'none';
    } else {
      if (!portalBtn) {
        portalBtn = document.createElement('button');
        portalBtn.id = 'bakaiFabPortalBtn';
        portalBtn.type = 'button';
        portalBtn.className = 'bakai-fab bakai-fab-portal no-print';
        portalBtn.innerHTML =
          '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round">' +
            '<rect x="3" y="3" width="7" height="7" rx="1.5"/>' +
            '<rect x="14" y="3" width="7" height="7" rx="1.5"/>' +
            '<rect x="3" y="14" width="7" height="7" rx="1.5"/>' +
            '<rect x="14" y="14" width="7" height="7" rx="1.5"/>' +
          '</svg>' +
          '<span class="bakai-fab-portal-lbl">פורטל</span>';
        portalBtn.addEventListener('click', function () {
          navigateToPortal();
        });
        document.body.appendChild(portalBtn);
      }
      portalBtn.style.display = 'flex';
      portalBtn.classList.toggle('portal-solo', homeHidden);
      const portalLabel = cachedRole === 'farm_worker' ? 'מעבר לפורטל העובדים' : 'מעבר לפורטל הראשי של בקאי-II';
      portalBtn.title = portalLabel;
      portalBtn.setAttribute('aria-label', portalLabel);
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

  function ensureVersionScript() {
    if (window.renderBakaiVersionBadge) {
      window.renderBakaiVersionBadge();
      return;
    }
    if (!document.head || document.getElementById('bakaiVersionAutoScript')) return;
    var sc = document.createElement('script');
    sc.id = 'bakaiVersionAutoScript';
    sc.src = '/static/bakai_version.js';
    sc.async = false;
    sc.onload = function () {
      if (window.renderBakaiVersionBadge) window.renderBakaiVersionBadge();
    };
    document.head.appendChild(sc);
  }

  function boot() {
    ensureVersionScript();
    if (!document.getElementById('bakaiFabHomeBtn') && (!_cfg.hideHome || !_cfg.hidePortal)) renderButtons();
    observeDrawers();
    fetchMeOnce().then(function () { renderButtons(); });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
