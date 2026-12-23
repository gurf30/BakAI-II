(function () {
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
      if (e && e.data === 'bakai-cowcard-close') window.closeBakAICowCard();
    });
    window.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') window.closeBakAICowCard();
    });
    document.body.appendChild(el);
    return el;
  }

  window.openBakAICowCard = function (cowTag, opts) {
    const o = opts || {};
    const farm = o.farmId || localStorage.getItem('bakai_active_farm') || '0320013';
    const mode = o.mode || 'full';
    const share = o.shareToken || new URLSearchParams(window.location.search).get('share') || '';
    const root = ensureModal();
    const frame = document.getElementById('bakaiCowCardFrame');
    let src = `/app/cowcard/?cow=${encodeURIComponent(String(cowTag || '').trim())}&farm=${encodeURIComponent(farm)}&mode=${encodeURIComponent(mode)}&embed=1`;
    if (share) src += `&share=${encodeURIComponent(share)}`;
    frame.src = src;
    root.style.display = 'flex';
  };

  window.closeBakAICowCard = function () {
    const root = document.getElementById('bakaiCowCardModalRoot');
    const frame = document.getElementById('bakaiCowCardFrame');
    if (frame) frame.src = 'about:blank';
    if (root) root.style.display = 'none';
  };
})();
