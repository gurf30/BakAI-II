import { addDays, courseSpan, diffDays, isDryOffDrug } from "@/lib/courseSpan";

// Turns the stored InjectionTask rows into gantt courses: one bar per course
// (start → end of treatment) plus the milk-discard tail. Read-only.

const d10 = (v) => (v ? String(v).slice(0, 10) : "");

// the day the lane stays busy: the treatment bar or its milk tail, whichever ends later
export const courseEnd = (c) => (c.milkEnd && c.milkEnd > c.end ? c.milkEnd : c.end);

function pushRow(courses, row, catalog, milkAllowed = true) {
  const inj = d10(row.injection_date);
  const span = courseSpan(row, catalog);
  if (!inj || !span) return;

  const saved = d10(row.milk_discard_until) || d10(row.milk_ok_date);
  const milkEnd = !milkAllowed
    ? null
    : saved && (!span.milkEnd || saved > span.milkEnd)
      ? saved
      : span.milkEnd;

  const last = courses[courses.length - 1];
  // consecutive days of the same treatment belong to one course
  if (last && inj <= addDays(last.end, 1) && span.start <= addDays(last.end, 1)) {
    if (span.end > last.end) last.end = span.end;
    if (milkAllowed && milkEnd && (!last.milkEnd || milkEnd > last.milkEnd)) {
      last.milkEnd = milkEnd;
    }
    if (!last.dose && row.dose) last.dose = row.dose;
    if (row.done === true) last.doneDates.push(inj);
    return;
  }

  courses.push({
    cow: String(row.cow_number ?? ""),
    drug: row.drug || "",
    dose: row.dose || "",
    treatment_type: row.treatment_type || "",
    section: row.section || "treatment",
    start: span.start,
    end: span.end,
    milkEnd: milkEnd || null,
    dryOff: isDryOffDrug(row.drug, catalog),
    doneDates: row.done === true ? [inj] : [],
  });
}

const isDoctorCourse = (c) =>
  c.section === "sync" && String(c.drug || "").toUpperCase().includes("DOCTOR");

// OvSynch: sync injections are given in the morning, except the last GB before
// the insemination, which is given in the evening.
function markSyncTiming(courses) {
  const sync = courses.filter((c) => c.section === "sync");
  if (!sync.length) return;
  sync.forEach((c) => {
    c.time = "morning";
  });
  const doctorStart = sync.filter(isDoctorCourse).map((c) => c.start).sort()[0];
  if (!doctorStart) return;
  const gbs = sync
    .filter((c) => !isDoctorCourse(c) && /^GB/i.test(String(c.drug || "")) && c.start < doctorStart)
    .sort((a, b) => a.start.localeCompare(b.start));
  if (gbs.length) gbs[gbs.length - 1].time = "evening";
}

/**
 * @returns {Array<{cow: string, count: number, lanes: Array<Array<object>>}>}
 */
export function buildGantt(rows, catalog, from, to, opts = {}) {
  const {
    section = "all",
    query = "",
    today = new Date().toISOString().slice(0, 10),
    nonMilking = null,
  } = opts;
  // a dry / young / fattening cow has no milk to throw away
  const noMilk = (cow) => (typeof nonMilking === "function" ? nonMilking(String(cow ?? "")) : false);

  const groups = new Map();
  const discardMarks = [];
  for (const t of rows || []) {
    const inj = d10(t.injection_date);
    if (!inj) continue;
    // a stored 'discard' row is one day of milk discard for that cow
    if (t.section === "discard") {
      if (noMilk(t.cow_number)) continue;
      discardMarks.push({
        cow: String(t.cow_number ?? ""),
        drug: t.drug || "",
        dose: t.dose || "",
        treatment_type: t.treatment_type || "",
        section: "discard",
        start: inj,
        end: inj,
        milkEnd: inj,
        milkOnly: true,
        dryOff: false,
        doneDates: [],
      });
      continue;
    }
    const key = [t.cow_number, t.drug, t.treatment_type, t.section].join("|");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(t);
  }

  const courses = [];
  for (const list of groups.values()) {
    list.sort((a, b) => d10(a.injection_date).localeCompare(d10(b.injection_date)));
    const merged = [];
    for (const row of list) pushRow(merged, row, catalog, !noMilk(row.cow_number));
    courses.push(...merged);
  }
  courses.push(...discardMarks);

  const q = String(query || "").trim();
  const visible = courses.filter((c) => {
    if (section !== "all" && c.section !== section) {
      // a stored milk-discard day belongs to the treatment chart
      if (!(section === "treatment" && c.section === "discard")) return false;
    }
    if (q && !String(c.cow).includes(q)) return false;
    // a treatment that already ended, milk-discard days included, is not shown
    if (courseEnd(c) < today) return false;
    return courseEnd(c) >= from && c.start <= to;
  });

  const byCow = new Map();
  for (const c of visible) {
    if (!byCow.has(c.cow)) byCow.set(c.cow, []);
    byCow.get(c.cow).push(c);
  }

  const out = [];
  for (const [cow, list] of byCow.entries()) {
    list.sort((a, b) => a.start.localeCompare(b.start) || a.drug.localeCompare(b.drug));
    markSyncTiming(list);
    // one milk-discard line per cow: the earliest start, the latest end
    const milk = list.reduce((acc, c) => {
      if (!c.milkEnd || c.milkEnd < c.start) return acc;
      if (!acc) return { start: c.start, end: c.milkEnd };
      return {
        start: c.start < acc.start ? c.start : acc.start,
        end: c.milkEnd > acc.end ? c.milkEnd : acc.end,
      };
    }, null);
    // overlapping treatments of the same cow get their own lane
    const lanes = [];
    for (const c of list) {
      // a stored milk-discard day is drawn on the row's milk line only
      if (c.milkOnly) continue;
      let lane = lanes.find((l) =>
        l.every((x) => !(c.start <= courseEnd(x) && x.start <= courseEnd(c)))
      );
      if (!lane) {
        lane = [];
        lanes.push(lane);
      }
      lane.push(c);
    }
    out.push({ cow, count: list.length, lanes, milk });
  }

  out.sort((a, b) => {
    const na = parseInt(a.cow, 10);
    const nb = parseInt(b.cow, 10);
    if (!isNaN(na) && !isNaN(nb)) return na - nb;
    return a.cow.localeCompare(b.cow);
  });
  return out;
}

export { diffDays };