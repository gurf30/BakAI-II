import { DEFAULT_FARM_ID, FARM_STORAGE_KEY, normalizeFarmId } from "@/lib/farm";

const SESSION_KEY = "bakai_gate_session_v1";
const TOKEN_STORAGE_KEY = "bakai_session_token";
const TOKEN_EXP_KEY = "bakai_session_exp";
const DEVICE_FARM_KEY = "bakai_device_farm";

export function getStoredToken() {
  try {
    const tok = localStorage.getItem(TOKEN_STORAGE_KEY) || "";
    const exp = Number(localStorage.getItem(TOKEN_EXP_KEY) || "0");
    if (!tok) return "";
    if (exp && Date.now() > exp) {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
      localStorage.removeItem(TOKEN_EXP_KEY);
      return "";
    }
    return tok;
  } catch {
    return "";
  }
}

export function authHeaders(extra = {}) {
  const headers = { ...(extra || {}) };
  const tok = getStoredToken();
  if (tok && !headers.Authorization && !headers.authorization) {
    headers.Authorization = `Bearer ${tok}`;
  }
  return headers;
}

export function getDeviceFarm() {
  try {
    const f = localStorage.getItem(DEVICE_FARM_KEY) || localStorage.getItem(FARM_STORAGE_KEY) || DEFAULT_FARM_ID;
    return normalizeFarmId(f);
  } catch {
    return DEFAULT_FARM_ID;
  }
}

export function setActiveFarm(farmId) {
  const norm = normalizeFarmId(farmId);
  try {
    localStorage.setItem(FARM_STORAGE_KEY, norm);
    localStorage.setItem(DEVICE_FARM_KEY, norm);
    window.dispatchEvent(new Event("farm-identity-changed"));
  } catch {}
  return norm;
}

export function getValidSession() {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const obj = JSON.parse(raw);
    if (obj && obj.exp && Date.now() > Number(obj.exp)) {
      localStorage.removeItem(SESSION_KEY);
      return null;
    }
    return obj;
  } catch {
    return null;
  }
}

function saveSession(data, targetUrlFarm = "") {
  const user = data?.user || {};
  const role = user.role || "farm_worker";
  const farmId = targetUrlFarm && (role === "super_admin" || normalizeFarmId(user.farm_id) === targetUrlFarm)
    ? normalizeFarmId(targetUrlFarm)
    : normalizeFarmId(user.farm_id || data?.default_farm_id || DEFAULT_FARM_ID);
  const session = {
    code_id: user.code_id || "",
    label: user.label || "",
    role,
    farm_id: farmId,
    isAdmin: role === "super_admin" || role === "farm_admin",
    canDelete: role === "super_admin" || role === "farm_admin",
    canEdit: role === "super_admin" || role === "farm_admin" || role === "farm_worker",
    exp: Date.now() + 7 * 24 * 3600 * 1000,
  };
  try {
    localStorage.setItem(SESSION_KEY, JSON.stringify(session));
    if (data?.session_token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, data.session_token);
      localStorage.setItem(TOKEN_EXP_KEY, String(Date.now() + 30 * 24 * 3600 * 1000));
    }
    setActiveFarm(farmId);
  } catch {}
  return session;
}

export async function restoreBakAISession(urlFarm = "") {
  try {
    const res = await fetch("/api/auth/me", {
      credentials: "same-origin",
      headers: authHeaders(),
    });
    if (!res.ok) return null;
    const data = await res.json();
    const u = data?.user || {};
    const normTarget = urlFarm ? normalizeFarmId(urlFarm) : "";
    if (normTarget && u.role !== "super_admin" && normalizeFarmId(u.farm_id) !== normTarget) {
      const allowedFarms = Array.isArray(data?.farms) ? data.farms.map((f) => normalizeFarmId(f.farm_id)) : [];
      if (!allowedFarms.includes(normTarget)) {
        return { mismatch: true, currentFarm: u.farm_id || "", currentLabel: u.label || "" };
      }
    }
    return saveSession(data, normTarget);
  } catch {
    return null;
  }
}

export async function loginWithCode({ code, farmId, enforceUrlFarm }) {
  const payload = { code: String(code || "").trim() };
  if (enforceUrlFarm) payload.farm_id = normalizeFarmId(enforceUrlFarm);
  const res = await fetch("/api/auth/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    const err = new Error(b.detail || "קוד שגוי");
    err.code = res.status === 403 ? "farmDenied" : (res.status === 401 ? "wrong" : "network");
    throw err;
  }
  const data = await res.json();
  if (farmId && data.user?.role === "super_admin") {
    data.default_farm_id = normalizeFarmId(farmId);
  }
  return saveSession(data, enforceUrlFarm || farmId || "");
}

export function isAdminMode() {
  const s = getValidSession();
  return s?.role === "super_admin";
}

export function getAdminUntil() {
  const s = getValidSession();
  return s?.exp || 0;
}

export function signOut() {
  try {
    localStorage.removeItem(SESSION_KEY);
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    localStorage.removeItem(TOKEN_EXP_KEY);
    fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
  } catch {}
}

export function gateErrorKey(code) {
  if (code === "farmInvalid") return "farmInvalid";
  if (code === "network") return "network";
  return "wrong";
}
