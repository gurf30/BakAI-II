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

function saveSession(data) {
  const user = data?.user || {};
  const farmId = normalizeFarmId(user.farm_id || data?.default_farm_id || DEFAULT_FARM_ID);
  const role = user.role || "farm_worker";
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

export async function restoreBakAISession() {
  try {
    const res = await fetch("/api/auth/me", {
      credentials: "same-origin",
      headers: authHeaders(),
    });
    if (!res.ok) return null;
    const data = await res.json();
    return saveSession(data);
  } catch {
    return null;
  }
}

export async function loginWithCode({ code, farmId }) {
  const res = await fetch("/api/auth/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: String(code || "").trim() }),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    const err = new Error(b.detail || "קוד שגוי");
    err.code = res.status === 401 ? "wrong" : "network";
    throw err;
  }
  const data = await res.json();
  if (farmId && data.user?.role === "super_admin") {
    data.default_farm_id = normalizeFarmId(farmId);
  }
  return saveSession(data);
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
