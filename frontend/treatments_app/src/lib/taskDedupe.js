import { normalizeDrugName } from "@/lib/drugImage";

// Hides duplicate rows in a day's task list, so screens and counters agree.
// Display only: no record is ever deleted — the database keeps every row.
// - an app-added (manual) treatment the excel/vet already covers for the SAME cow + drug — hidden
// - identical rows (same cow, drug, method and course dates) — shown once
const sameDrug = (a, b) => {
  const na = normalizeDrugName(a);
  const nb = normalizeDrugName(b);
  if (na && nb) return na === nb;
  return String(a || "").trim().toLowerCase() === String(b || "").trim().toLowerCase();
};

export function dedupeTasks(input) {
  const list = Array.isArray(input) ? input : [];
  const d10 = (v) => (v ? String(v).slice(0, 10) : "");
  // the days a treatment covers (its course dates, else the injection day)
  const span = (t) => {
    const d = d10(t.injection_date);
    return [d10(t.start_date) || d, d10(t.end_date) || d];
  };
  const rangesOverlap = (a, b) => {
    const [as, ae] = span(a);
    const [bs, be] = span(b);
    return !!as && !!ae && !!bs && !!be && as <= be && bs <= ae;
  };

  const fromExcel = list.filter((t) => t.source !== "manual");
  const dupes = list.filter(
    (t) =>
      t.source === "manual" &&
      fromExcel.some(
        (e) =>
          e.cow_number === t.cow_number &&
          e.drug === t.drug &&
          e.treatment_type === t.treatment_type &&
          rangesOverlap(e, t)
      )
  );
  const removedIds = dupes.map((d) => d.id);

  let rest = list.filter((t) => !removedIds.includes(t.id));
  rest = rest.filter(
    (t) =>
      t.source !== "manual" ||
      !fromExcel.some((e) => e.cow_number === t.cow_number && sameDrug(e.drug, t.drug) && rangesOverlap(e, t))
  );

  // a course's days are separate rows — the day is part of the identity
  const dKey = (t) =>
    `${t.cow_number}|${t.drug}|${t.treatment_type}|${d10(t.start_date)}|${d10(t.end_date)}|${d10(t.injection_date)}`;
  const unique = new Map();
  for (const t of rest) {
    const k = dKey(t);
    if (!unique.has(k)) unique.set(k, t);
    else if (t.done && !unique.get(k).done) unique.set(k, t);
  }

  return { list: [...unique.values()], removedIds };
}