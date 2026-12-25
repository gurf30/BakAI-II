import React, { useState } from "react";
import moment from "moment";
import { addDays, diffDays } from "@/lib/courseSpan";
import { GT } from "@/lib/ganttTranslations";
import MethodGlyph from "@/components/injection/MethodGlyph";
import TimeGlyph from "@/components/injection/TimeGlyph";
import MilkPourGlyph from "@/components/injection/MilkPourGlyph";
import CowInfoDialog from "@/components/injection/CowInfoDialog";

const LABEL_W = 66;
// a lane holds one treatment bar; a row with milk discard gets one extra band
const LANE_H = 46;
const BAR_TOP = 2;
const BAR_H = 40;
const MILK_H = 22;
const COLORS = { treatment: "#0284c7", sync: "#2563eb", dryOff: "#4338ca" };
// sync injections are told apart by the hormone used
const SYNC_COLORS = { PG: "#db2777", GB: "#0e7490", DOCTOR: "#a21caf" };

function syncColor(drug) {
  const name = String(drug || "").toUpperCase();
  if (name.startsWith("PG")) return SYNC_COLORS.PG;
  if (name.startsWith("GB")) return SYNC_COLORS.GB;
  if (name.includes("DOCTOR")) return SYNC_COLORS.DOCTOR;
  return COLORS.sync;
}

// the insemination day is marked, not drawn as a bar
const isInsemination = (course) =>
  course.section === "sync" && String(course.drug || "").toUpperCase().includes("DOCTOR");
const HATCH = "repeating-linear-gradient(45deg, #f59e0b 0 2px, #fde68a 2px 4px)";

const pct = (n) => `${n}%`;

// the drug name already carries the dose (TRIMADOX-2CC / 2cc) — no need to repeat it
function courseLabel(course) {
  const drug = String(course.drug || "").trim();
  const dose = String(course.dose || "").trim();
  if (!dose) return drug;
  if (drug.toLowerCase().includes(dose.toLowerCase())) return drug;
  return `${drug} · ${dose}`;
}

function rowMilkSpan(milk, from, to, cw) {
  if (!milk || !milk.start || !milk.end) return null;
  const s = milk.start < from ? from : milk.start;
  const e = milk.end > to ? to : milk.end;
  if (e < s) return null;
  const days = diffDays(s, e) + 1;
  return { left: diffDays(from, s) * cw, width: days * cw, days };
}

// One milk-discard line per cow: from the first injection that requires discard
// to the last day any of that cow's treatments keeps milk out.
function MilkLine({ milk, from, to, cw, lang }) {
  const span = rowMilkSpan(milk, from, to, cw);
  if (!span) return null;
  return (
    <div
      className="relative"
      style={{ height: MILK_H }}
      title={`${GT.legendMilk[lang] || GT.legendMilk.he} · ${milk.start} → ${milk.end}`}
    >
      <div
        className="absolute rounded-sm"
        style={{
          insetInlineStart: pct(span.left),
          width: pct(span.width),
          top: 2,
          height: 18,
          backgroundImage: HATCH,
          border: "1px solid #f59e0b",
        }}
      >
        {/* a pouring glass on every day milk has to be thrown away */}
        {Array.from({ length: span.days }, (_, j) => (
          <span
            key={`milk-${j}`}
            className="absolute flex items-center justify-center"
            style={{
              insetInlineStart: pct((100 / span.days) * j),
              width: pct(100 / span.days),
              top: 1,
            }}
          >
            <MilkPourGlyph color="#7c2d12" size={15} />
          </span>
        ))}
      </div>
    </div>
  );
}

function CourseBar({ course, from, to, cw, lang }) {
  const label = courseLabel(course);

  // outside the visible range — its milk days show on the row's milk line
  if (course.start > to || course.end < from) return null;

  const s = course.start < from ? from : course.start;
  const e = course.end > to ? to : course.end;
  const left = diffDays(from, s) * cw;
  const len = diffDays(s, e) + 1;
  const width = len * cw;

  const barColor =
    course.section === "sync" ? syncColor(course.drug) : COLORS[course.section] || COLORS.treatment;

  if (isInsemination(course)) {
    return (
      <div
        className="absolute flex items-center gap-1 overflow-hidden rounded px-1"
        title={`${label} · ${course.start}`}
        style={{
          insetInlineStart: pct(left),
          width: pct(width),
          minWidth: "fit-content",
          top: BAR_TOP,
          height: BAR_H,
          backgroundColor: SYNC_COLORS.DOCTOR,
        }}
      >
        <span
          className="shrink-0"
          style={{
            width: 7,
            height: 7,
            transform: "rotate(45deg)",
            backgroundColor: "#ffffff",
            borderRadius: 1,
          }}
        />
        <span className="truncate text-[0.6875rem] font-bold leading-none text-white">{label}</span>
      </div>
    );
  }

  return (
    <div className="absolute inset-0">
      <div
        className="absolute overflow-hidden rounded"
        title={`${label} · ${course.start} → ${course.end}`}
        style={{
          insetInlineStart: pct(left),
          width: course.dryOff ? `max(7px, ${cw}%)` : pct(width),
          minWidth: "fit-content",
          top: BAR_TOP,
          height: BAR_H,
          backgroundColor: course.dryOff
            ? COLORS.dryOff
            : course.section === "sync"
              ? barColor
              : COLORS[course.section] || COLORS.treatment,
        }}
      >
        {/* the drug name, with the time of day on a sync injection */}
        <div className="flex items-center gap-1 px-1" style={{ height: 13 }}>
          <span className="whitespace-nowrap text-[0.6875rem] font-bold leading-none text-white">
            {label}
          </span>
          {course.section === "sync" && <TimeGlyph time={course.time} color="#ffffff" size={10} />}
        </div>
        {/* the method, drawn big, on every day of the course */}
        <div className="flex items-center" style={{ height: BAR_H - 13 }}>
          {Array.from({ length: len }, (_, j) => (
            <span
              key={`glyph-${j}`}
              className="relative flex shrink-0 items-center justify-center"
              style={{ width: pct(100 / len) }}
            >
              <MethodGlyph type={course.treatment_type} color="#ffffff" size={26} />
              {(course.doneDates || []).includes(addDays(s, j)) && (
                <span
                  className="absolute rounded-full bg-white"
                  style={{ width: 4, height: 4, top: 1, insetInlineEnd: 3 }}
                />
              )}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}

// The printed and on-screen gantt sheet: cows as rows, days as columns.
export default function GanttChart({ from, to, days, rows, lang }) {
  const cw = 100 / days.length;
  // the cow number opens that cow's treatment details
  const [openCow, setOpenCow] = useState(null);
  const gridStyle = {
    backgroundImage: "linear-gradient(to right, #e2e8f0 1px, transparent 1px)",
    backgroundSize: `${cw}% 100%`,
    backgroundColor: "#ffffff",
  };

  return (
    <div className="gantt-chart" style={{ minWidth: 680 }}>
      <div className="flex" style={{ borderBottom: "1px solid #cbd5e1" }}>
        <div
          className="shrink-0 flex items-center justify-center text-[0.6875rem] font-bold"
          style={{ width: LABEL_W, color: "#64748b" }}
        >
          {GT.cow[lang] || GT.cow.he}
        </div>
        <div className="grow flex">
          {days.map((d) => {
            const m = moment(d);
            const weekend = m.day() === 5 || m.day() === 6;
            return (
              <div
                key={d}
                className="text-center leading-tight"
                style={{
                  width: pct(cw),
                  paddingBlock: 2,
                  backgroundColor: weekend ? "#f1f5f9" : "#ffffff",
                }}
              >
                <div className="text-[0.75rem] font-bold" style={{ color: "#0f172a" }}>
                  {m.format("D")}
                </div>
                {days.length <= 31 && (
                  <div className="text-[0.625rem]" style={{ color: "#94a3b8" }}>
                    {m.locale(lang).format("dd")}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {rows.map((row) => (
        <div
          key={row.cow}
          className="gantt-row flex"
          style={{ borderBottom: "1px solid #eef2f7", breakInside: "avoid" }}
        >
          <div
            className="shrink-0 flex flex-col items-center justify-center"
            style={{ width: LABEL_W }}
          >
            <button
              type="button"
              dir="ltr"
              onClick={() => setOpenCow(row.cow)}
              className="text-[0.875rem] font-extrabold underline decoration-dotted underline-offset-2"
              style={{ color: "#2B4C7E", fontFamily: "var(--font-heading)" }}
            >
              {row.cow}
            </button>
            {row.count > 1 && (
              <span className="text-[0.625rem] font-bold leading-none" style={{ color: "#94a3b8" }}>
                {row.count}
              </span>
            )}
          </div>
          <div className="grow relative" style={gridStyle}>
            {row.lanes.map((lane, i) => (
              <div key={i} className="relative" style={{ height: LANE_H }}>
                {lane.map((course, j) => (
                  <CourseBar
                    key={`${course.drug}-${course.start}-${j}`}
                    course={course}
                    from={from}
                    to={to}
                    cw={cw}
                    lang={lang}
                  />
                ))}
              </div>
            ))}
            <MilkLine milk={row.milk} from={from} to={to} cw={cw} lang={lang} />
          </div>
        </div>
      ))}

      <CowInfoDialog
        cowNumber={openCow}
        open={!!openCow}
        onOpenChange={(v) => {
          if (!v) setOpenCow(null);
        }}
      />
    </div>
  );
}