(function () {
  let _loadedFarm = '';
  let _loadedShare = '';
  let _frameReady = false;
  let _pendingCow = null;
  const _prefetched = new Map();

  function _resolveFarm() {
    try {
      return (window.FARM_ID) || localStorage.getItem('bakai_active_farm') || '0320013';
    } catch (_) {
      return '0320013';
    }
  }

  function ensureModal() {
    let el = document.getElementById('bakaiCowCardModalRoot');
    if (el) return el;
    el = document.createElement('div');
    el.id = 'bakaiCowCardModalRoot';
    el.style.cssText = 'position:fixed;inset:0;z-index:9999;background:rgba(15,23,42,0.62);display:none;align-items:center;justify-content:center;padding:10px;';
    el.innerHTML = `
      <div style="width:100%;max-width:960px;height:90vh;background:#fff;border-radius:14px;overflow:hidden;box-shadow:0 20px 50px rgba(0,0,0,0.35);display:flex;flex-direction:column;">
        <iframe id="bakaiCowCardFrame" style="width:100%;height:100%;border:0;" title="BakAI-II כרטיס פרה רשמי"></iframe>
      </div>`;
    el.addEventListener('click', function (e) {
      if (e.target === el) window.closeBakAICowCard();
    });
    window.addEventListener('message', function (e) {
      if (!e) return;
      if (e.data === 'bakai-cowcard-close') {
        window.closeBakAICowCard();
      } else if (e.data && e.data.type === 'bakai-cowcard-ready') {
        _frameReady = true;
        if (_pendingCow) {
          const p = _pendingCow;
          _pendingCow = null;
          _dispatchWarmLoad(p.cowTag, p.farm, p.mode);
        }
      }
    });
    window.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') window.closeBakAICowCard();
    });
    document.body.appendChild(el);
    return el;
  }

  function _dispatchWarmLoad(cowTag, farm, mode) {
    const frame = document.getElementById('bakaiCowCardFrame');
    if (!frame || !frame.contentWindow) return false;
    frame.contentWindow.postMessage({
      type: 'bakai-load-cow',
      cowTag: String(cowTag || '').trim(),
      farmId: farm,
      mode: mode || 'full',
    }, '*');
    return true;
  }

  window.prefetchBakAICowCard = function (cowTag, farmId) {
    const tag = String(cowTag || '').trim().replace(/^#/, '');
    if (!/^\d{2,6}$/.test(tag)) return;
    const farm = farmId || _resolveFarm();
    const key = `${farm}:${tag}`;
    const now = Date.now();
    if (_prefetched.has(key) && (now - _prefetched.get(key)) < 60000) return;
    _prefetched.set(key, now);
    try {
      const headers = {};
      const tok = localStorage.getItem('bakai_session_token') || '';
      if (tok) headers.Authorization = 'Bearer ' + tok;
      const share = new URLSearchParams(window.location.search).get('share') || '';
      if (share) headers['X-Vet-Share'] = share;
      fetch(`/api/farms/${encodeURIComponent(farm)}/animals/${encodeURIComponent(tag)}`, {
        credentials: 'same-origin',
        headers,
      }).then((r) => r.ok ? r.json() : null).then((data) => {
        if (data && data.cow) {
          try {
            data._cached_at = Date.now();
            localStorage.setItem(`bakai_cowcard_cache_${farm}_${tag}`, JSON.stringify(data));
          } catch (_) {}
        }
      }).catch(() => {});
    } catch (_) {}
  };

  window.openBakAICowCard = function (cowTag, opts) {
    const o = opts || {};
    const tag = String(cowTag || '').trim().replace(/^#/, '');
    const farm = o.farmId || _resolveFarm();
    const mode = o.mode || 'full';
    const share = o.shareToken || new URLSearchParams(window.location.search).get('share') || '';
    const root = ensureModal();
    const frame = document.getElementById('bakaiCowCardFrame');
    root.style.display = 'flex';

    // Warm iframe path: instant switch without cold HTML/JS/auth reload
    if (_frameReady && _loadedFarm === farm && _loadedShare === share && frame && frame.src && frame.src !== 'about:blank') {
      _dispatchWarmLoad(tag, farm, mode);
      return;
    }

    _frameReady = false;
    _loadedFarm = farm;
    _loadedShare = share;
    _pendingCow = { cowTag: tag, farm, mode };
    let src = `/app/cowcard/?cow=${encodeURIComponent(tag)}&farm=${encodeURIComponent(farm)}&mode=${encodeURIComponent(mode)}&embed=1`;
    if (share) src += `&share=${encodeURIComponent(share)}`;
    frame.src = src;
  };

  window.closeBakAICowCard = function () {
    const root = document.getElementById('bakaiCowCardModalRoot');
    if (root) root.style.display = 'none';
    // Keep iframe warm in memory for instant next open instead of resetting to about:blank
  };

  // Pre-warm hidden iframe lazily after page settle & prefetch on hover/touch of cow buttons
  function _isEmbedSelf() {
    try { return new URLSearchParams(window.location.search).get('embed') === '1'; } catch (_) { return false; }
  }

  function _prewarm() {
    if (_isEmbedSelf()) return;
    if (document.getElementById('bakaiCowCardModalRoot')) return;
    const root = ensureModal();
    const frame = document.getElementById('bakaiCowCardFrame');
    const farm = _resolveFarm();
    const share = new URLSearchParams(window.location.search).get('share') || '';
    _loadedFarm = farm;
    _loadedShare = share;
    let src = `/app/cowcard/?farm=${encodeURIComponent(farm)}&mode=full&embed=1`;
    if (share) src += `&share=${encodeURIComponent(share)}`;
    frame.src = src;
  }

  function _wirePrefetch() {
    if (_isEmbedSelf()) return;
    const handler = (e) => {
      const btn = e.target && e.target.closest && e.target.closest('.tag-link, .cow-link, .bakai1-hero-num');
      if (!btn) return;
      const m = (btn.textContent || '').match(/\b(\d{2,6})\b/);
      if (m) window.prefetchBakAICowCard(m[1]);
    };
    document.addEventListener('pointerenter', handler, true);
    document.addEventListener('touchstart', handler, { passive: true, capture: true });
    setTimeout(() => {
      if ('requestIdleCallback' in window) requestIdleCallback(_prewarm, { timeout: 2500 });
      else _prewarm();
    }, 900);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _wirePrefetch);
  else _wirePrefetch();
})();
