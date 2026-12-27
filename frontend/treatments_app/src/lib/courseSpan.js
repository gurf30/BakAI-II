import { base44 } from "@/api/base44Client";
import { normalizeDrugName } from "@/lib/drugImage";

// A treatment course spans several days, but the database holds one row per
// injection day (excel rows often hold the whole course in a single row).
// This module works out each course's span from the row's own dates, falling
// back to the drug catalog, and never writes or deletes anything.

const d10 = (v) => (v ? String(v).slice(0, 10) : "");

const DAY = 24 * 60 * 60 * 1000;
const toDate = (d) => new Date(`${d}T00:00:00Z`).getTime();
export const addDays = (d, n) =>
  new Date(toDate(d) + n * DAY).toISOString().slice(0, 10);
export const diffDays = (a, b) => Math.round((toDate(b) - toDate(a)) / DAY);

const posInt = (v) => {
  const n = parseInt(String(v ?? "").trim(), 10);
  return Number.isFinite(n) && n > 0 ? n : 0;
};

// A dry-off (יבוש) treatment is given once, when the cow is dried off — it is
// never part of the daily injection list.
export const isDryOffMethod = (method) => String(method || "").trim() === "יבוש";

export function isDryOffDrug(name, catalog = {}) {
  return (catalog[normalizeDrugName(name)] || {}).dryOff === true;
}

let catalogPromise = null;

// Build normalized drug course lookup map directly from an already-fetched DrugCatalog list.
export function buildDrugCourseMap(list = []) {
  const map = {};
  (Array.isArray(list) ? list : []).forEach((d) => {
    const key = normalizeDrugName(d.name);
    if (!key) return;
    map[key] = {
      days: posInt(d.default_injections),
      discard: posInt(d.milk_discard_days),
      dryOff: isDryOffMethod(d.method),
    };
  });
  return map;
}

// drug name (normalized) → { days, discard } from DrugCatalog
export function loadDrugCourseInfo() {
  if (!catalogPromise) {
    catalogPromise = base44.entities.DrugCatalog.list("-created_date", 1000)
      .then((list) => buildDrugCourseMap(list))
      .catch(() => ({}));
  }
  return catalogPromise;
}

/**
 * The course a single row describes. A row is one injection, on the day it was
 * given; it only spans several days when the drug's own protocol says so, and
 * never longer than the course window the row records.
 * @returns {{start: string, end: string, total: number, milkEnd: string|null}}
 */
export function courseSpan(row, catalog = {}) {
  const inj = d10(row?.injection_date);
  const rowStart = d10(row?.start_date);
  const start = inj || rowStart;
  if (!start) return null;
  const recorded = d10(row?.end_date);
  const drug = catalog[normalizeDrugName(row?.drug)] || {};
  const days = drug.days || 0;

  let total = 1;
  if (row?.source === "manual" && recorded && recorded >= start) {
    total = diffDays(start, recorded) + 1;
  } else if (days > 1) {
    total = days;
    // a shorter course recorded on the row wins over the drug's default length
    if (recorded && recorded >= start && diffDays(start, recorded) + 1 < total) {
      total = diffDays(start, recorded) + 1;
    }
  } else if (recorded && recorded > start) {
    total = diffDays(start, recorded) + 1;
  }

  const end = addDays(start, total - 1);
  const milkEnd = drug.discard ? addDays(end, drug.discard) : null;
  return { start, end, total, milkEnd };
}

/**
 * The cards to show on one day: every course covering that day, once.
 * Rows of the same cow + drug + method that fall inside one course belong to
 * that course; each day keeps its own row (and its own "done") when it has one.
 */
export function expandDay(rows, selectedDate, catalog = {}) {
  const byKey = new Map();

  for (const t of rows || []) {
    if (t.section === "discard") continue;
    // dry-off treatments are never a daily injection
    if (isDryOffDrug(t.drug, catalog)) continue;
    const inj = d10(t.injection_date);
    if (!inj) continue;
    const key = [t.cow_number, t.drug, t.treatment_type].join("|");
    if (!byKey.has(key)) byKey.set(key, []);
    byKey.get(key).push(t);
  }

  // real 'discard' rows are single-day records — shown as they are
  const out = (rows || []).filter(
    (t) => t.section === "discard" && d10(t.injection_date) === selectedDate
  );

  for (const list of byKey.values()) {
    list.sort((a, b) => d10(a.injection_date).localeCompare(d10(b.injection_date)));

    const courses = [];
    for (const row of list) {
      const span = courseSpan(row, catalog);
      if (!span) continue;
      const inj = d10(row.injection_date);
      // a row inside the course is one more of its days; a later row starts a new one
      let course = courses[courses.length - 1];
      if (!course || inj > course.end || inj < course.start) {
        course = { start: span.start, end: span.end, rows: [] };
        courses.push(course);
      }
      course.rows.push(row);
    }

    for (const course of courses) {
      if (selectedDate < course.start || selectedDate > course.end) continue;
      const own = course.rows.find((t) => d10(t.injection_date) === selectedDate);
      const base = own || course.rows[0];
      const saved = d10(base.milk_discard_until);
      const drug = catalog[normalizeDrugName(base.drug)] || {};

      out.push({
        ...base,
        course_day: diffDays(course.start, selectedDate) + 1,
        course_total: diffDays(course.start, course.end) + 1,
        course_done: course.rows.filter((t) => t.done === true).length,
        course_end: course.end,
        milk_until: saved || (drug.discard ? addDays(course.end, drug.discard) : ""),
      });
    }
  }
  return out;
}