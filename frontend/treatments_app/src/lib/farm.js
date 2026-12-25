// Multi-farm context helpers unified with BakAI-II Neon farm IDs.
export const FARMS = {
  "0320013": "משק גורפינקל",
};

export const DEFAULT_FARM_ID = "0320013";
export const FARM_STORAGE_KEY = "bakai_active_farm";

export function normalizeFarmId(id) {
  const s = String(id || "").trim();
  if (!s || s === "320013") return "0320013";
  return s;
}

export function getUrlFarm() {
  try {
    const raw = (new URLSearchParams(window.location.search).get("farm") || "").trim();
    return raw ? normalizeFarmId(raw) : "";
  } catch {
    return "";
  }
}

export function getFarmId() {
  let fromUrl = "";
  try {
    fromUrl = (new URLSearchParams(window.location.search).get("farm") || "").trim();
  } catch {
    fromUrl = "";
  }
  if (fromUrl) {
    const norm = normalizeFarmId(fromUrl);
    try {
      window.localStorage.setItem(FARM_STORAGE_KEY, norm);
    } catch {}
    return norm;
  }
  let saved = "";
  try {
    saved = (window.localStorage.getItem(FARM_STORAGE_KEY) || "").trim();
  } catch {
    saved = "";
  }
  return normalizeFarmId(saved || DEFAULT_FARM_ID);
}

export function farmName(farmId) {
  return FARMS[normalizeFarmId(farmId)] || "";
}

export function farmLabel(farmId) {
  const norm = normalizeFarmId(farmId);
  const name = farmName(norm);
  return name ? `רפת ${norm} · ${name}` : `רפת ${norm}`;
}
