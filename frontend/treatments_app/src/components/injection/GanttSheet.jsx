import React from "react";
import moment from "moment";
import GanttChart from "@/components/injection/GanttChart";
import GanttLegend from "@/components/injection/GanttLegend";
import { GT } from "@/lib/ganttTranslations";
import { APP_VERSION } from "@/lib/version";

// One printed gantt sheet: its own title, its own cows and its own chart.
export default function GanttSheet({
  title,
  empty,
  color,
  variant = "treatment",
  from,
  to,
  days,
  rows,
  lang,
  farmLabel,
  loading,
}) {
  const t = (key) => GT[key][lang] || GT[key].he;
  const cows = rows.length;
  const total = rows.reduce((n, r) => n + r.count, 0);

  return (
    <div
      className="gantt-sheet overflow-hidden bg-white"
      style={{ border: "1px solid #e2e8f0", borderRadius: 10 }}
    >
      <div
        className="flex flex-wrap items-center justify-between gap-2 px-2 py-1.5"
        style={{ borderBottom: "1px solid #e2e8f0", backgroundColor: "#f8fafc" }}
      >
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span
              className="inline-block rounded-sm"
              style={{ width: 10, height: 10, backgroundColor: color }}
            />
            <div className="text-[0.9375rem] font-extrabold" style={{ color: "#0f172a" }}>
              {title}
            </div>
          </div>
          <div className="text-[0.8125rem] font-bold" style={{ color: "#475569" }}>
            {t("farm")}: {farmLabel} · {t("range")}:{" "}
            <span dir="ltr">
              {moment(from).format("DD/MM/YYYY")} – {moment(to).format("DD/MM/YYYY")}
            </span>{" "}
            · {cows} {t("cows")} · {total} {t("treatments")}
          </div>
        </div>
        <div className="text-[0.6875rem] font-bold" style={{ color: "#94a3b8" }}>
          {t("printed")} <span dir="ltr">{moment().format("DD/MM/YYYY HH:mm")}</span> ·{" "}
          {t("version")} {APP_VERSION}
        </div>
      </div>

      {loading ? (
        <div className="flex justify-center py-10">
          <div className="w-8 h-8 border-4 border-slate-200 border-t-emerald-600 rounded-full animate-spin" />
        </div>
      ) : rows.length === 0 ? (
        <div className="py-8 text-center text-[0.9375rem] font-bold" style={{ color: "#64748b" }}>
          {empty}
        </div>
      ) : (
        <div className="overflow-x-auto">
          <GanttChart from={from} to={to} days={days} rows={rows} lang={lang} />
        </div>
      )}

      <GanttLegend lang={lang} variant={variant} />
    </div>
  );
}