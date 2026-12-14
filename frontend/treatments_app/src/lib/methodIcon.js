import { base44 } from "@/api/base44Client";

// Shared normalization — strips spaces/hyphens/quotes and unifies
// הזרקה/הזרקת spelling so excel values and catalog names match.
function normKey(name) {
  return String(name || "")
    .replace(/[\s\-'"׳״]/g, "")
    .replace("הזרקת", "הזרקה")
    // "עירוי תת עורי" is the same treatment as "הזרקה תת-עורית"
    .replace(/^עירויתתעורי(ת)?$/, "הזרקהתתעורית");
}

let catalogPromise = null;
function loadCatalog() {
  if (!catalogPromise) {
    catalogPromise = base44.entities.MethodCatalog.list()
      .then((list) =>
        (Array.isArray(list) ? list : [])
          .filter((m) => m.icon_url)
          .map((m) => ({ key: normKey(m.name), url: m.icon_url }))
      )
      .catch(() => []);
  }
  return catalogPromise;
}

// Resolves a treatment-type icon from the catalog when the task has no method image.
export async function resolveMethodIcon(treatmentType) {
  const key = normKey(treatmentType);
  if (!key) return null;
  const catalog = await loadCatalog();
  const hit = catalog.find((c) => c.key === key);
  return hit ? hit.url : null;
}