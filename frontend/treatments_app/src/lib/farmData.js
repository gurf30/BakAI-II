import { getFarmId } from "@/lib/farm";
import { authHeaders } from "@/lib/bakaiLogin";

const MEM_CAT_CACHE = new Map();
const CACHEABLE_CATALOGS = new Set(["DrugCatalog", "MethodCatalog", "NoaDiagnosis", "AllowedCow", "InjectionRules", "SyncMeta"]);

function readCatCache(farmId, entity, maxAgeMs = 5 * 60 * 1000) {
  const key = `${farmId}:${entity}`;
  const mem = MEM_CAT_CACHE.get(key);
  if (mem && Date.now() - mem.ts < maxAgeMs) return mem.data;
  try {
    const raw = localStorage.getItem(`bakai_treat_cat_v2_${key}`);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && parsed.data && Date.now() - parsed.ts < maxAgeMs) {
        MEM_CAT_CACHE.set(key, parsed);
        return parsed.data;
      }
    }
  } catch {}
  return null;
}

export function writeCatCache(farmId, entity, data) {
  const entry = { ts: Date.now(), data };
  const key = `${farmId}:${entity}`;
  MEM_CAT_CACHE.set(key, entry);
  try {
    localStorage.setItem(`bakai_treat_cat_v2_${key}`, JSON.stringify(entry));
  } catch {}
}

export function readBootCache(farmId, date) {
  try {
    const raw = localStorage.getItem(`bakai_treat_boot_${farmId}_${date}`);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function writeBootCache(farmId, date, data) {
  try {
    localStorage.setItem(`bakai_treat_boot_${farmId}_${date}`, JSON.stringify(data));
  } catch {}
}

export async function fetchHomeBootstrap(date) {
  const farmId = getFarmId();
  const res = await fetch(
    `/api/farms/${encodeURIComponent(farmId)}/treatments/home-bootstrap?date=${encodeURIComponent(date)}`,
    { credentials: "same-origin", headers: authHeaders() }
  );
  if (res.status === 401) {
    window.dispatchEvent(new Event("farm-access-denied"));
    throw new Error("Unauthorized");
  }
  if (!res.ok) throw new Error(`home-bootstrap ${res.status}`);
  const d = await res.json();
  if (Array.isArray(d.drug_catalog)) writeCatCache(farmId, "DrugCatalog", d.drug_catalog);
  if (Array.isArray(d.method_catalog)) writeCatCache(farmId, "MethodCatalog", d.method_catalog);
  writeBootCache(farmId, date, d);
  return d;
}

const TRANSIENT_STATUS = new Set([408, 429, 500, 502, 503, 504]);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function fetchWithTimeout(url, opts = {}, timeoutMs = 15000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    return await fetch(url, { ...opts, signal: ctrl.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function call(payload) {
  const farmId = getFarmId();
  const isRead = ["list", "filter", "get", "count", "aggregate"].includes(payload?.action);
  const canRetry = isRead || (payload?.action === "update" && payload?.entity === "InjectionTask");
  if (payload?.action === "list" && CACHEABLE_CATALOGS.has(payload?.entity)) {
    const cached = readCatCache(farmId, payload.entity);
    if (cached) return cached;
  }
  const maxAttempts = canRetry ? 3 : 1;
  let lastErr = null;
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      const res = await fetchWithTimeout(
        `/api/farms/${encodeURIComponent(farmId)}/treatments/farm-data`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify(payload),
        },
        15000
      );
      if (res.status === 401 || res.status === 403) {
        if (res.status === 401) {
          window.dispatchEvent(new Event("farm-access-denied"));
        }
        const b = await res.json().catch(() => ({}));
        const err = new Error(b.detail || "אין הרשאה לפעולה זו");
        err.status = res.status;
        err.permanent = true;
        throw err;
      }
      if (!res.ok) {
        const b = await res.json().catch(() => ({}));
        const err = new Error(b.detail || `farmData failed (${res.status})`);
        err.status = res.status;
        err.permanent = [400, 404, 422].includes(res.status);
        if (canRetry && TRANSIENT_STATUS.has(res.status) && attempt < maxAttempts - 1) {
          lastErr = err;
          await sleep(attempt === 0 ? 700 : 1600);
          continue;
        }
        throw err;
      }
      const data = await res.json();
      if (payload?.action === "list" && CACHEABLE_CATALOGS.has(payload?.entity)) {
        writeCatCache(farmId, payload.entity, data);
      }
      return data;
    } catch (err) {
      if (err?.permanent || !canRetry || attempt >= maxAttempts - 1) {
        throw err;
      }
      lastErr = err;
      await sleep(attempt === 0 ? 700 : 1600);
    }
  }
  throw lastErr || new Error("farmData failed");
}

export async function fetchStateVersion() {
  const farmId = getFarmId();
  const res = await fetch(`/api/farms/${encodeURIComponent(farmId)}/treatments/state-version`, {
    credentials: "same-origin",
    headers: authHeaders(),
  });
  if (res.status === 401) {
    window.dispatchEvent(new Event("farm-access-denied"));
    throw new Error("Unauthorized");
  }
  if (!res.ok) throw new Error(`state-version ${res.status}`);
  return res.json();
}

export const farmData = {
  list: (entity, sort, limit, skip) =>
    call({ action: "list", entity, sort, limit, skip }),
  filter: (entity, query, sort, limit, skip) =>
    call({ action: "filter", entity, query, sort, limit, skip }),
  get: (entity, id) =>
    call({ action: "get", entity, id }),
  count: (entity, query) =>
    call({ action: "count", entity, query }),
  create: (entity, data) =>
    call({ action: "create", entity, data }),
  bulkCreate: (entity, data) =>
    call({ action: "bulkCreate", entity, data }),
  update: (entity, id, data) =>
    call({ action: "update", entity, id, data }),
  bulkUpdate: (entity, updates) =>
    call({ action: "bulkUpdate", entity, updates }),
  updateMany: (entity, ids, data) =>
    call({ action: "updateMany", entity, ids, data }),
  delete: (entity, id) =>
    call({ action: "delete", entity, id }),
  deleteMany: (entity, ids) =>
    call({ action: "deleteMany", entity, ids }),
  aggregate: (entity, query, field, operation) =>
    call({ action: "aggregate", entity, query, field, operation }),
};
