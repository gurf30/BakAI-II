// Milk-discard rows for the daily screen, derived from treatment rows.
// A treatment row (section 'treatment') that requires milk discard and whose
// milk_discard_until is still ahead covers the whole discard period, so the
// selected day shows one row per cow — no stored 'discard' record is needed.

const day = (d) => (d ? String(d).slice(0, 10) : "");

// last discarding day: the saved milk_discard_until, or — for excel rows that
// only carry milk_ok_date — that date, which already includes the days after
// the end of the course
function lastDiscardDay(t) {
  return day(t.milk_discard_until) || day(t.milk_ok_date);
}

const byCowNumber = (a, b) => {
  const na = parseInt(a.cow_number, 10);
  const nb = parseInt(b.cow_number, 10);
  if (!isNaN(na) && !isNaN(nb)) return na - nb;
  return String(a.cow_number).localeCompare(String(b.cow_number));
};

/**
 * @param {Array} rows treatment rows that may still be discarding on the day
 * @param {string} selectedDate YYYY-MM-DD
 * @param {Array} realCows cows that already have a real 'discard' row that day
 */
export function buildDiscardRows(rows, selectedDate, realCows = []) {
  const taken = new Set(realCows.map((c) => String(c)));
  const byCow = new Map();

  const sortedRows = [...(rows || [])].sort((a, b) =>
    day(b.injection_date).localeCompare(day(a.injection_date))
  );

  for (const t of sortedRows) {
    if (t.section !== "treatment") continue;
    if (t.milk_discard_required !== true) continue;
    const until = lastDiscardDay(t);
    if (!until || until < selectedDate) continue;
    const cow = String(t.cow_number ?? "");
    if (!cow || taken.has(cow)) continue;

    const group = byCow.get(cow) || {
      cow_number: cow,
      drugs: [],
      sourceTasks: [],
      seenCourses: new Set(),
      until: "",
      okDate: "",
    };
    if (t.drug && !group.drugs.includes(t.drug)) group.drugs.push(t.drug);
    const cKey = `${t.drug || ""}|${t.treatment_type || ""}|${day(t.start_date) || day(t.injection_date)}`;
    if (!group.seenCourses.has(cKey)) {
      group.seenCourses.add(cKey);
      group.sourceTasks.push(t);
    }
    if (until > group.until) group.until = until;
    const ok = day(t.milk_ok_date);
    if (ok && ok > group.okDate) group.okDate = ok;
    byCow.set(cow, group);
  }

  return [...byCow.values()]
    .map((g) => ({
      id: `discard-${g.cow_number}`,
      derived: true,
      section: "discard",
      cow_number: g.cow_number,
      drug: g.drugs.join(", "),
      milk_discard_until: g.until,
      milk_ok_date: g.okDate && g.okDate > g.until ? g.okDate : null,
      sourceTasks: g.sourceTasks,
    }))
    .sort(byCowNumber);
}