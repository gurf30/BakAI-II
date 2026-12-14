import { getFarmId } from "@/lib/farm";
import { authHeaders } from "@/lib/bakaiLogin";

async function call(payload) {
  const farmId = getFarmId();
  const res = await fetch(`/api/farms/${encodeURIComponent(farmId)}/treatments/farm-data`, {
    method: "POST",
    credentials: "same-origin",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  if (res.status === 401 || res.status === 403) {
    if (res.status === 401) {
      window.dispatchEvent(new Event("farm-access-denied"));
    }
    const b = await res.json().catch(() => ({}));
    throw new Error(b.detail || "אין הרשאה לפעולה זו");
  }
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    throw new Error(b.detail || `farmData failed (${res.status})`);
  }
  return res.json();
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
