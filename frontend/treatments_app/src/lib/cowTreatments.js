import moment from "moment";

const dayOf = (d) => (d ? String(d).slice(0, 10) : "");

// "14/09/2026"
export const fmtDate = (d) => (d ? moment(d).format("DD/MM/YYYY") : "");

// "14/09 – 18/09/2026" (start first, works in RTL too)
export const fmtRange = (s, e) => {
  if (s && e) return `${moment(s).format("DD/MM")} – ${moment(e).format("DD/MM/YYYY")}`;
  return fmtDate(s || e);
};

const nextDay = (d) => (d ? moment(d).add(1, "day").format("YYYY-MM-DD") : "");

// Groups one cow's task records into whole treatment courses: consecutive days
// of the same drug and method are one course. Reports how many of its days are done.
export function groupCowTreatments(tasks, currentTaskId) {
  const groups = [];
  const sorted = [...(tasks || [])].sort((a, b) =>
    (dayOf(a.injection_date) || dayOf(a.start_date)).localeCompare(
      dayOf(b.injection_date) || dayOf(b.start_date)
    )
  );

  for (const t of sorted) {
    const inj = dayOf(t.injection_date) || dayOf(t.start_date);
    const start = dayOf(t.start_date) || inj;
    const end = dayOf(t.end_date) || inj;
    // the course this injection continues, if any
    const g = groups.find(
      (x) =>
        x.drug === t.drug &&
        x.treatment_type === t.treatment_type &&
        inj &&
        inj <= nextDay(x.end_date || x.start_date)
    );

    if (!g) {
      groups.push({
        key: [t.drug, t.treatment_type, start].join("|"),
        drug: t.drug,
        treatment_type: t.treatment_type,
        reason: t.reason_noa_name || t.reason || "",
        reason_leg: t.reason_leg && t.reason_leg !== "כללי" ? t.reason_leg : "",
        reason_note: t.reason_note || "",
        start_date: start,
        end_date: end,
        milk_discard_until: dayOf(t.milk_discard_until),
        milk_ok_date: dayOf(t.milk_ok_date),
        total: 1,
        done: t.done ? 1 : 0,
        isCurrent: t.id === currentTaskId,
      });
      continue;
    }

    g.total += 1;
    if (t.done) g.done += 1;
    if (!g.reason && (t.reason_noa_name || t.reason)) {
      g.reason = t.reason_noa_name || t.reason;
      g.reason_leg = t.reason_leg && t.reason_leg !== "כללי" ? t.reason_leg : "";
      g.reason_note = t.reason_note || "";
    }
    if (t.id === currentTaskId) g.isCurrent = true;
    if (start && start < g.start_date) g.start_date = start;
    if (end && end > (g.end_date || "")) g.end_date = end;
    if (t.milk_discard_until) {
      const d = dayOf(t.milk_discard_until);
      if (!g.milk_discard_until || d > g.milk_discard_until) g.milk_discard_until = d;
    }
    if (t.milk_ok_date) {
      const d = dayOf(t.milk_ok_date);
      if (!g.milk_ok_date || d > g.milk_ok_date) g.milk_ok_date = d;
    }
  }

  // newest course first
  return groups.sort((a, b) => String(b.start_date).localeCompare(String(a.start_date)));
}