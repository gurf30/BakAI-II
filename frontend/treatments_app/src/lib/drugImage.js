import { base44 } from "@/api/base44Client";

// Excel drug names carry dose suffixes the catalog doesn't have —
// "PROCACTIVE-30CC" / "Actionis 25 cc" -> "procactive" / "actionis"
export function normalizeDrugName(name) {
  return String(name || "")
    .toLowerCase()
    .replace(/[\s-]*\d+[\s.]*cc$/, "")
    .replace(/[\s_-]+/g, "");
}

let catalogPromise = null;
function loadCatalog() {
  if (!catalogPromise) {
    catalogPromise = base44.entities.DrugCatalog.list()
      .then((list) => {
        const entries = [];
        for (const d of Array.isArray(list) ? list : []) {
          if (!d || !d.info_url) continue;
          const k1 = normalizeDrugName(d.name);
          if (k1) entries.push({ key: k1, url: d.info_url });
          const k2 = normalizeDrugName(d.noa_name);
          if (k2 && k2 !== k1) entries.push({ key: k2, url: d.info_url });
        }
        return entries;
      })
      .catch(() => []);
  }
  return catalogPromise;
}

// Resolves a drug image from the catalog when the task has no image of its own.
// Exact normalized match only — substring matching would mix up similar drugs.
export async function resolveDrugImage(drugName) {
  const key = normalizeDrugName(drugName);
  if (!key) return null;
  const catalog = await loadCatalog();
  const hit = catalog.find((c) => c.key === key);
  return hit ? hit.url : null;
}